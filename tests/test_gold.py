"""
Unit tests for the Gold star schema build.

    python -m unittest discover -s tests -v
"""

from __future__ import annotations

import datetime as dt
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from sentinelbank.canonical import combine, map_ibm_aml, map_paysim  # noqa: E402
from sentinelbank.gold import GOLD_FACT_COLUMNS, build_gold  # noqa: E402
from test_canonical import IBM_CSV, PAYSIM_CSV, read  # noqa: E402

# One extra IBM row where an account pays itself (e.g. Reinvestment).
SELF_TRANSFER = "2022/09/03 09:00,001,800059C00,001,800059C00,50.00,US Dollar,50.00,US Dollar,Reinvestment,0\n"


class GoldBuildTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.silver = combine(map_ibm_aml(read(IBM_CSV + SELF_TRANSFER)), map_paysim(read(PAYSIM_CSV)))
        cls.gold = build_gold(cls.silver)

    def test_dim_date_covers_every_day_without_gaps(self):
        d = self.gold["dim_date"]
        self.assertEqual(d["date_key"].tolist(), [20220901, 20220902, 20220903])
        self.assertEqual(d.loc[0, "date"], dt.date(2022, 9, 1))
        self.assertEqual(d["day_name"].tolist(), ["Thursday", "Friday", "Saturday"])
        self.assertEqual(d["is_weekend"].tolist(), [False, False, True])

    def test_dim_currency_flags_bitcoin(self):
        c = self.gold["dim_currency"].set_index("currency_code")
        self.assertEqual(sorted(c.index), ["EUR", "USD", "XBT"])
        self.assertEqual(c.loc["XBT", "currency_name"], "Bitcoin")
        self.assertTrue(c.loc["XBT", "is_crypto"])
        self.assertFalse(c.loc["XBT", "is_iso4217"])
        self.assertTrue(c.loc["EUR", "is_iso4217"])

    def test_dim_party_types_and_activity(self):
        p = self.gold["dim_party"].set_index("party_key")
        self.assertTrue(p.index.is_unique)
        self.assertEqual(p.loc["PAYSIM:M1979787155", "party_type"], "MERCHANT")
        self.assertEqual(p.loc["PAYSIM:C1231006815", "party_type"], "CUSTOMER")
        self.assertEqual(p.loc["IBM:10:80152E780", "party_type"], "ACCOUNT")
        self.assertEqual(p.loc["IBM:10:80152E780", "bank_id"], 10)
        # The self-transfer account is both payer and payee of one row.
        self.assertEqual(p.loc["IBM:1:800059C00", ["txn_out_count", "txn_in_count"]].tolist(), [1, 1])
        # Every transaction has one payer and one payee.
        self.assertEqual(p["txn_out_count"].sum(), len(self.silver))
        self.assertEqual(p["txn_in_count"].sum(), len(self.silver))

    def test_gold_fact_flags_and_columns(self):
        f = self.gold["fact_transaction"].set_index("transaction_id")
        self.assertEqual(["transaction_id", *f.columns], GOLD_FACT_COLUMNS)
        self.assertEqual(int(f["is_cross_currency"].sum()), 1)   # USD paid, EUR received
        self.assertEqual(int(f["is_self_transfer"].sum()), 1)
        self.assertEqual(len(f), len(self.silver))

    def test_non_canonical_input_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "missing"):
            build_gold(self.silver.drop(columns="event_ts"))


if __name__ == "__main__":
    unittest.main()
