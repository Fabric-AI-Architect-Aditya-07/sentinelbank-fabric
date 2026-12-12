"""
Unit tests for the re-ranking model, alert scoring and ranking metrics (ADR-005).

    python -m unittest discover -s tests -v
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tests"))

import rerank_alerts  # noqa: E402

from sentinelbank.features import FEATURES  # noqa: E402
from sentinelbank.rerank import LogisticModel, label_alerts, ranking_metrics, score_alerts  # noqa: E402
from sentinelbank.rules import run_rules  # noqa: E402
from test_rules import RATES, ibm  # noqa: E402


def toy(n: int = 400, seed: int = 7) -> tuple[pd.DataFrame, pd.Series]:
    rng = np.random.default_rng(seed)
    X = pd.DataFrame({"signal": rng.normal(size=n), "noise": rng.normal(size=n), "constant": 1.0})
    y = pd.Series(rng.random(n) < 1 / (1 + np.exp(-(3 * X["signal"] - 2))))
    return X, y


class ModelTest(unittest.TestCase):
    def test_fit_reaches_the_optimum(self):
        X, y = toy()
        model = LogisticModel(l2=1.0, balance_classes=False).fit(X, y)
        Z = model._design(X.to_numpy(dtype=float))
        p = 1 / (1 + np.exp(-Z @ model.coef))
        grad = Z.T @ (p - y.to_numpy(dtype=float)) + np.r_[0.0, np.full(3, 1.0)] * model.coef
        self.assertLess(np.max(np.abs(grad)), 1e-6)

    def test_learns_the_signal(self):
        X, y = toy()
        coef = LogisticModel().fit(X, y).coefficients()
        self.assertEqual(coef.index[0], "signal")
        self.assertGreater(coef["signal"], 1.0)
        self.assertEqual(coef["constant"], 0.0)   # zero-variance feature has no pull

    def test_needs_both_classes(self):
        X, _ = toy(20)
        with self.assertRaisesRegex(ValueError, "both classes"):
            LogisticModel().fit(X, pd.Series(False, index=X.index))

    def test_json_round_trip_scores_identically(self):
        X, y = toy()
        model = LogisticModel().fit(X, y)
        again = LogisticModel.from_json(model.to_json())
        pd.testing.assert_series_equal(model.predict_proba(X), again.predict_proba(X))
        with self.assertRaisesRegex(ValueError, "model_version"):
            LogisticModel.from_json(model.to_json().replace('"model_version": 1', '"model_version": 99'))

    def test_scoring_uses_feature_names_not_positions(self):
        X, y = toy()
        model = LogisticModel().fit(X, y)
        pd.testing.assert_series_equal(model.predict_proba(X), model.predict_proba(X[["noise", "constant", "signal"]]))
        with self.assertRaisesRegex(ValueError, "signal"):
            model.predict_proba(X.drop(columns="signal"))

    def test_contributions_add_up_to_the_score(self):
        X, y = toy()
        model = LogisticModel().fit(X, y)
        log_odds = model.contributions(X).sum(axis=1) + model.coef[0]
        np.testing.assert_allclose(1 / (1 + np.exp(-log_odds)), model.predict_proba(X).to_numpy())

    def test_unfitted_model_is_an_error(self):
        with self.assertRaisesRegex(ValueError, "not fitted"):
            LogisticModel().coefficients()


class AlertScoringTest(unittest.TestCase):
    def setUp(self):
        # FAN_OUT by A (5 payees, one suspicious) and by Z (5 payees, none suspicious).
        rows = [(1, "A", f"P{i}", 10 * (i + 1), "USD", int(i == 2)) for i in range(5)]
        rows += [(1, "Z", f"Q{i}", 10, "USD", 0) for i in range(5)]
        self.fact = ibm(*rows)
        self.alerts, self.links = run_rules(self.fact, RATES)
        self.scores = pd.Series(np.linspace(0.1, 0.9, len(self.fact)), index=self.fact["transaction_id"].astype("string"))

    def test_alert_score_is_the_highest_linked_score(self):
        ranked = score_alerts(self.alerts, self.links, self.scores).set_index("party_key")
        ids = self.fact["transaction_id"]
        self.assertAlmostEqual(ranked.loc["IBM:1:A", "ml_score"], self.scores.iloc[4])
        self.assertEqual(ranked.loc["IBM:1:A", "ml_top_transaction_id"], ids.iloc[4])
        self.assertAlmostEqual(ranked.loc["IBM:1:Z", "ml_score"], 0.9)
        self.assertEqual(len(ranked), len(self.alerts))

    def test_missing_transaction_score_is_an_error(self):
        with self.assertRaisesRegex(ValueError, "no score"):
            score_alerts(self.alerts, self.links, self.scores.iloc[:3])

    def test_labels(self):
        labels = label_alerts(self.alerts, self.links, self.fact)
        self.assertEqual(dict(zip(self.alerts["party_key"], labels)), {"IBM:1:A": True, "IBM:1:Z": False})


class RankingMetricsTest(unittest.TestCase):
    def test_hand_computed(self):
        m = ranking_metrics(pd.Series([0.9, 0.8, 0.7, 0.1]), pd.Series([True, False, True, False]), ks=(2,))
        self.assertAlmostEqual(m["average_precision"], (1 / 1 + 2 / 3) / 2)
        self.assertEqual((m["precision_at_2"], m["recall_at_2"]), (0.5, 0.5))
        self.assertEqual((m["alerts"], m["suspicious_alerts"], m["prevalence"]), (4, 2, 0.5))

    def test_order_not_input_position_decides(self):
        m = ranking_metrics(pd.Series([0.1, 0.9]), pd.Series([False, True]), ks=(1,))
        self.assertEqual((m["average_precision"], m["precision_at_1"]), (1.0, 1.0))

    def test_ties_keep_input_order_and_no_positives(self):
        m = ranking_metrics(pd.Series([0.5, 0.5]), pd.Series([False, True]), ks=(1,))
        self.assertEqual(m["precision_at_1"], 0.0)
        empty = ranking_metrics(pd.Series([0.5]), pd.Series([False]), ks=(1,))
        self.assertEqual((empty["average_precision"], empty["recall_at_1"]), (0.0, 0.0))


class SampleRerankTest(unittest.TestCase):
    """End to end on the IBM AML sample. Pinned like the rules baseline: a change that moves these fails CI."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        with redirect_stdout(StringIO()):
            cls.metrics = rerank_alerts.main(["--out", cls.tmp.name, "--check"]).set_index("queue")
        cls.ranked = pd.read_csv(Path(cls.tmp.name, "ranked_alerts.csv.gz"))

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_outputs(self):
        for name in ("ranked_alerts.csv.gz", "rerank_metrics.csv", "model.json", "coefficients.csv"):
            self.assertTrue(Path(self.tmp.name, name).exists(), name)
        model = LogisticModel.from_json(Path(self.tmp.name, "model.json").read_text(encoding="utf-8"))
        self.assertEqual(model.features, FEATURES)

    def test_every_alert_is_scored_and_ranked_within_its_day(self):
        self.assertEqual(len(self.ranked), 1_440)
        self.assertFalse(self.ranked["ml_score"].isna().any())
        self.assertTrue(self.ranked.groupby("alert_date")["ml_rank_in_day"].apply(lambda r: r.tolist() == list(range(1, len(r) + 1))).all())
        self.assertTrue(self.ranked.groupby("alert_date")["ml_score"].is_monotonic_decreasing.all())

    def test_held_out_results_are_pinned(self):
        m = self.metrics
        self.assertEqual((m.loc["ml_score", "alerts"], m.loc["ml_score", "suspicious_alerts"]), (567, 16))
        self.assertAlmostEqual(m.loc["ml_score", "average_precision"], 0.3897, places=3)
        self.assertAlmostEqual(m.loc["rules_by_amount", "average_precision"], 0.1945, places=3)
        self.assertAlmostEqual(m.loc["rules_by_txn_count", "average_precision"], 0.1801, places=3)
        self.assertEqual(m.loc["ml_score", "recall_at_100"], 13 / 16)
        self.assertEqual(m.loc["rules_by_amount", "recall_at_100"], 5 / 16)

    def test_cutoff_after_the_last_suspicious_alert_is_an_error(self):
        with self.assertRaisesRegex(ValueError, "train-until"), redirect_stdout(StringIO()):
            rerank_alerts.main(["--out", self.tmp.name, "--train-until", "2022-12-31"])


if __name__ == "__main__":
    unittest.main()
