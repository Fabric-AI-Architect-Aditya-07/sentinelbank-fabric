"""
Unit tests for the re-ranking features (ADR-005).

    python -m unittest discover -s tests -v
"""

from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from sentinelbank.canonical import IBM_TXN_TYPES, PAYSIM_TXN_TYPES, combine, map_ibm_aml, map_paysim  # noqa: E402
from sentinelbank.features import FEATURES, TXN_TYPES, transaction_features  # noqa: E402
from test_canonical import IBM_CSV, PAYSIM_CSV, read  # noqa: E402
from test_rules import RATES, ibm  # noqa: E402


def features(*rows: tuple) -> tuple[pd.DataFrame, pd.DataFrame]:
    fact = ibm(*rows)
    return fact, transaction_features(fact, RATES)


def row(fact: pd.DataFrame, X: pd.DataFrame, i: int) -> pd.Series:
    return X.loc[fact["transaction_id"].iloc[i]]


class FeatureTest(unittest.TestCase):
    def test_shape_index_and_types(self):
        fact, X = features((1, "A", "B", 100, "USD", 0), (1, "B", "C", 50, "EUR", 1))
        self.assertEqual(list(X.columns), FEATURES)
        self.assertEqual(list(X.index), list(fact["transaction_id"]))
        self.assertTrue(all(dtype == float for dtype in X.dtypes))
        self.assertFalse(X.isna().any().any())

    def test_amount_type_and_round_amount(self):
        fact, X = features((1, "A", "B", 100, "USD", 0), (1, "A", "C", 99.5, "EUR", 0))
        first, second = row(fact, X, 0), row(fact, X, 1)
        self.assertAlmostEqual(first["log_amount_usd"], math.log1p(100))
        self.assertAlmostEqual(second["log_amount_usd"], math.log1p(99.5 * 1.2))
        self.assertEqual((first["round_amount"], second["round_amount"]), (1.0, 0.0))
        self.assertEqual(first["type_ach"], 1.0)
        self.assertEqual(first[[f for f in FEATURES if f.startswith("type_") and f != "type_ach"]].sum(), 0.0)
        self.assertEqual(first["cross_bank"], 0.0)

    def test_new_pair_uses_event_time_not_row_order(self):
        fact = ibm((1, "A", "B", 10, "USD", 0), (1, "A", "B", 20, "USD", 0), (2, "A", "B", 30, "USD", 0))
        # Shuffle rows: the earliest payment must still be the new one.
        X = transaction_features(fact.iloc[[2, 1, 0]].reset_index(drop=True), RATES)
        new = X["new_pair"].reindex(fact["transaction_id"]).tolist()
        self.assertEqual(new, [1.0, 0.0, 0.0])

    def test_daily_counterparty_counts_stay_in_their_day(self):
        fact, X = features(
            (1, "A", "B", 10, "USD", 0), (1, "A", "C", 10, "USD", 0), (1, "A", "C", 10, "USD", 0),
            (2, "A", "D", 10, "USD", 0),
        )
        day1, day2 = row(fact, X, 0), row(fact, X, 3)
        self.assertAlmostEqual(day1["log_payer_day_txns"], math.log1p(3))
        self.assertAlmostEqual(day1["log_payer_day_payees"], math.log1p(2))
        self.assertAlmostEqual(day1["log_payer_day_out_usd"], math.log1p(30))
        self.assertAlmostEqual(day2["log_payer_day_payees"], math.log1p(1))
        self.assertAlmostEqual(row(fact, X, 1)["log_payee_day_txns"], math.log1p(2))

    def test_payee_pays_out_same_day(self):
        fact, X = features((1, "A", "B", 10, "USD", 0), (1, "B", "C", 10, "USD", 0), (2, "C", "D", 10, "USD", 0))
        self.assertEqual(X["payee_pays_out_same_day"].reindex(fact["transaction_id"]).tolist(), [1.0, 0.0, 0.0])

    def test_label_is_not_an_input(self):
        rows = [(1, "A", "B", 10, "USD", 0), (1, "B", "C", 9000, "USD", 0)]
        _, clean = features(*rows)
        _, flagged = features(*[(d, p, q, a, c, 1) for d, p, q, a, c, _ in rows])
        # transaction_id hashes every source field, the label included, so compare values only.
        pd.testing.assert_frame_equal(clean.reset_index(drop=True), flagged.reset_index(drop=True))

    def test_paysim_wallets_without_a_bank(self):
        fact = combine(map_ibm_aml(read(IBM_CSV)), map_paysim(read(PAYSIM_CSV)))
        X = transaction_features(fact, {**RATES, "XBT": 20_000.0})
        wallet = (fact["source_system"] == "PAYSIM").to_numpy()
        self.assertTrue(wallet.any())
        self.assertFalse(X.isna().any().any())
        self.assertEqual(X.loc[wallet, "cross_bank"].sum(), 0.0)
        # Every row has exactly one known type.
        self.assertTrue((X[[f"type_{t.lower()}" for t in TXN_TYPES]].sum(axis=1) == 1).all())

    def test_every_canonical_type_is_a_feature(self):
        self.assertEqual(set(TXN_TYPES), set(IBM_TXN_TYPES.values()) | set(PAYSIM_TXN_TYPES.values()))


if __name__ == "__main__":
    unittest.main()
