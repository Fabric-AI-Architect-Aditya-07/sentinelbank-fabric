"""
Unit tests for the Gold alert tables (ADR-006).

    python -m unittest discover -s tests -v
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tests"))

import build_gold as build_gold_script  # noqa: E402
from sentinelbank.gold import GOLD_ALERT_COLUMNS, GOLD_ALERT_TXN_COLUMNS, RULES, build_gold_alerts  # noqa: E402
from sentinelbank.rerank import label_alerts, score_alerts  # noqa: E402
from sentinelbank.rules import RULE_IDS, run_rules  # noqa: E402
from test_rules import RATES, ibm  # noqa: E402


class GoldAlertTest(unittest.TestCase):
    """B receives 12,000 EUR-equivalent and passes it on: one PASS_THROUGH alert, one payment each way."""

    @classmethod
    def setUpClass(cls):
        cls.fact = ibm((1, "A", "B", 10_000, "EUR", 1), (1, "B", "C", 12_000, "USD", 0), (1, "X", "Y", 5, "USD", 0))
        alerts, cls.links = run_rules(cls.fact, RATES)
        scores = pd.Series([0.2, 0.8, 0.1], index=cls.fact["transaction_id"].astype("string"))
        ranked = score_alerts(alerts, cls.links, scores)
        ranked["is_suspicious"] = label_alerts(alerts, cls.links, cls.fact).to_numpy()
        cls.ranked = ranked.assign(is_holdout=True, ml_rank_in_day=1)
        cls.gold = build_gold_alerts(cls.fact, cls.ranked, cls.links, RATES)

    def test_alert_row(self):
        alerts = self.gold["fact_alert"]
        self.assertEqual(list(alerts.columns), GOLD_ALERT_COLUMNS)
        row = alerts.iloc[0]
        self.assertEqual(
            (len(alerts), row["rule_id"], row["party_key"], row["date_key"], row["txn_count"]),
            (1, "PASS_THROUGH", "IBM:1:B", 20220901, 2),
        )
        self.assertTrue(row["is_suspicious"])

    def test_direction_and_counterparty_are_seen_from_the_alerted_party(self):
        t = self.gold["fact_alert_transaction"]
        self.assertEqual(list(t.columns), GOLD_ALERT_TXN_COLUMNS)
        self.assertEqual(t["direction"].tolist(), ["IN", "OUT"])
        self.assertEqual(t["counterparty_key"].tolist(), ["IBM:1:A", "IBM:1:C"])
        self.assertEqual(t["amount_usd"].tolist(), [12_000.0, 12_000.0])
        self.assertEqual(t["is_top_transaction"].tolist(), [False, True])

    def test_link_without_an_alert_is_an_error(self):
        with self.assertRaisesRegex(ValueError, "no matching"):
            build_gold_alerts(self.fact, self.ranked.iloc[:0], self.links, RATES)

    def test_every_rule_is_described(self):
        self.assertEqual(list(RULES), RULE_IDS)


class SampleGoldAlertTest(unittest.TestCase):
    def test_sample_tables_agree_with_each_other(self):
        with tempfile.TemporaryDirectory() as tmp, redirect_stdout(StringIO()):
            build_gold_script.main(["--out", tmp])
            alerts = pd.read_csv(Path(tmp, "fact_alert.csv.gz"))
            linked = pd.read_csv(Path(tmp, "fact_alert_transaction.csv.gz"))
            parties = pd.read_csv(Path(tmp, "dim_party.csv.gz"), usecols=["party_key"])
            days = pd.read_csv(Path(tmp, "dim_date.csv"))
        self.assertEqual((len(alerts), int(alerts["is_suspicious"].sum())), (1_440, 25))
        self.assertTrue(alerts["alert_id"].is_unique)
        self.assertFalse(linked.duplicated(["alert_id", "transaction_id"]).any())
        self.assertTrue(alerts["party_key"].isin(parties["party_key"]).all())
        self.assertTrue(alerts["date_key"].isin(days["date_key"]).all())

        per_alert = linked.groupby("alert_id").agg(n=("transaction_id", "size"), usd=("amount_usd", "sum"), top=("is_top_transaction", "sum"))
        per_alert = per_alert.reindex(alerts["alert_id"])
        self.assertEqual(per_alert["n"].tolist(), alerts["txn_count"].tolist())
        self.assertTrue(((per_alert["usd"].to_numpy() - alerts["total_amount_usd"].to_numpy()) ** 2 < 1e-2).all())
        self.assertTrue((per_alert["top"] == 1).all())


if __name__ == "__main__":
    unittest.main()
