"""
Unit tests for the canonical transaction mappings (ADR-002). No database and no
raw files needed; PaySim cases use small inline fixtures.

    python -m unittest discover -s tests -v
"""

from __future__ import annotations

import io
import sys
import unittest
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from sentinelbank.canonical import (  # noqa: E402
    CANONICAL_COLUMNS,
    CANONICAL_SCHEMA,
    combine,
    map_ibm_aml,
    map_paysim,
)

TRANS = ROOT / "data" / "sample" / "aml_trans_sample.csv"

IBM_CSV = """Timestamp,From Bank,Account,To Bank,Account,Amount Received,Receiving Currency,Amount Paid,Payment Currency,Payment Format,Is Laundering
2022/09/01 00:25,010,80152E780,0015625,81173FE50,5.87,US Dollar,5.87,US Dollar,Credit Card,0
2022/09/01 00:15,001,80005C0A1,01588,8003AC471,0.016891,Bitcoin,0.016891,Bitcoin,Bitcoin,1
2022/09/02 13:05,012,800132EC0,0020,8000EBD30,925.10,Euro,1000.00,US Dollar,Wire,0
"""

PAYSIM_CSV = """step,type,amount,nameOrig,oldbalanceOrg,newbalanceOrig,nameDest,oldbalanceDest,newbalanceDest,isFraud,isFlaggedFraud
1,PAYMENT,9839.64,C1231006815,170136.0,160296.36,M1979787155,0.0,0.0,0,0
2,TRANSFER,181.0,C1305486145,181.0,0.0,C553264065,0.0,0.0,1,0
25,TRANSFER,250000.00,C1000000001,250000.00,0.0,C2000000002,10.0,250010.0,1,1
"""


def read(text: str) -> pd.DataFrame:
    return pd.read_csv(io.StringIO(text), dtype=str)


class IbmAmlMappingTest(unittest.TestCase):
    def setUp(self):
        self.raw = read(IBM_CSV)
        self.fact = map_ibm_aml(self.raw)

    def test_columns_and_dtypes_match_schema(self):
        self.assertEqual(list(self.fact.columns), CANONICAL_COLUMNS)
        self.assertEqual(len(CANONICAL_COLUMNS), 25)
        for col, dtype in CANONICAL_SCHEMA.items():
            with self.subTest(column=col):
                self.assertEqual(self.fact[col].dtype, pd.Series(dtype=dtype).dtype)

    def test_party_keys_use_integer_bank_ids(self):
        row = self.fact.iloc[0]
        self.assertEqual(row["payer_party_key"], "IBM:10:80152E780")
        self.assertEqual(row["payee_party_key"], "IBM:15625:81173FE50")
        self.assertEqual(row["payer_bank_id"], 10)
        self.assertEqual(row["payee_party_type"], "ACCOUNT")

    def test_currencies_types_and_amounts(self):
        self.assertEqual(self.fact["currency_sent"].tolist(), ["USD", "XBT", "USD"])
        self.assertEqual(self.fact["currency_received"].tolist(), ["USD", "XBT", "EUR"])
        self.assertEqual(self.fact["txn_type"].tolist(), ["CARD", "CRYPTO", "WIRE"])
        self.assertEqual(self.fact["source_txn_type"].tolist(), ["Credit Card", "Bitcoin", "Wire"])
        self.assertAlmostEqual(self.fact.loc[1, "amount_sent"], 0.016891)  # not rounded
        self.assertEqual(self.fact.loc[2, "amount_sent"], 1000.00)
        self.assertEqual(self.fact.loc[2, "amount_received"], 925.10)

    def test_ids_are_deterministic_and_order_independent(self):
        again = map_ibm_aml(self.raw.iloc[::-1])
        self.assertEqual(set(again["transaction_id"]), set(self.fact["transaction_id"]))
        self.assertTrue(self.fact["transaction_id"].str.fullmatch(r"IBM-[0-9a-f]{20}").all())

    def test_identical_rows_get_distinct_ids(self):
        doubled = map_ibm_aml(pd.concat([self.raw, self.raw.iloc[[0]]]))
        self.assertTrue(doubled["transaction_id"].is_unique)
        self.assertEqual(doubled["source_row_number"].tolist(), [1, 2, 3, 4])

    def test_unknown_currency_stops_the_load(self):
        bad = self.raw.copy()
        bad.loc[0, "Payment Currency"] = "Doubloon"
        with self.assertRaisesRegex(ValueError, "Doubloon"):
            map_ibm_aml(bad)

    def test_committed_sample_maps_cleanly(self):
        fact = map_ibm_aml(pd.read_csv(TRANS, dtype=str))
        self.assertEqual(len(fact), 176_402)
        self.assertTrue(fact["transaction_id"].is_unique)
        self.assertEqual(int(fact["is_suspicious"].sum()), 168)
        self.assertTrue(fact["is_flagged_by_source"].isna().all())
        self.assertTrue(fact["payer_balance_before"].isna().all())


class PaySimMappingTest(unittest.TestCase):
    def setUp(self):
        self.raw = read(PAYSIM_CSV)
        self.fact = map_paysim(self.raw)

    def test_columns_and_keys(self):
        self.assertEqual(list(self.fact.columns), CANONICAL_COLUMNS)
        self.assertEqual(self.fact.loc[0, "payer_party_key"], "PAYSIM:C1231006815")
        self.assertTrue(self.fact["payer_bank_id"].isna().all())
        self.assertTrue(self.fact["transaction_id"].str.fullmatch(r"PS-[0-9a-f]{20}").all())
        self.assertEqual(set(self.fact["channel"]), {"MOBILE_WALLET"})

    def test_step_is_anchored_to_wall_clock_time(self):
        self.assertEqual(
            self.fact["event_ts"].tolist(),
            [pd.Timestamp("2022-09-01 00:00"), pd.Timestamp("2022-09-01 01:00"), pd.Timestamp("2022-09-02 00:00")],
        )
        custom = map_paysim(self.raw, epoch=pd.Timestamp("2023-01-01"), currency="KES")
        self.assertEqual(custom.loc[2, "event_ts"], pd.Timestamp("2023-01-02 00:00"))
        self.assertEqual(set(custom["currency_sent"]), {"KES"})

    def test_merchant_balances_are_null(self):
        merchant, customer = self.fact.iloc[0], self.fact.iloc[2]
        self.assertEqual(merchant["payee_party_type"], "MERCHANT")
        self.assertTrue(pd.isna(merchant["payee_balance_before"]))
        self.assertEqual(merchant["payer_balance_before"], 170136.0)
        self.assertEqual(customer["payee_party_type"], "CUSTOMER")
        self.assertEqual(customer["payee_balance_after"], 250010.0)

    def test_label_and_source_flag_stay_separate(self):
        self.assertEqual(self.fact["is_suspicious"].tolist(), [False, True, True])
        self.assertEqual(self.fact["is_flagged_by_source"].tolist(), [False, False, True])

    def test_unknown_type_stops_the_load(self):
        bad = self.raw.copy()
        bad.loc[0, "type"] = "REFUND"
        with self.assertRaisesRegex(ValueError, "REFUND"):
            map_paysim(bad)


class CombineTest(unittest.TestCase):
    def test_both_sources_form_one_table(self):
        fact = combine(map_ibm_aml(read(IBM_CSV)), map_paysim(read(PAYSIM_CSV)))
        self.assertEqual(list(fact.columns), CANONICAL_COLUMNS)
        self.assertEqual(fact["source_system"].value_counts().to_dict(), {"IBM_AML": 3, "PAYSIM": 3})
        self.assertTrue(fact["transaction_id"].is_unique)
        self.assertEqual(int(fact["is_suspicious"].sum()), 3)

    def test_duplicate_ids_are_rejected(self):
        ibm = map_ibm_aml(read(IBM_CSV))
        with self.assertRaisesRegex(ValueError, "Duplicate transaction_id"):
            combine(ibm, ibm)


if __name__ == "__main__":
    unittest.main()
