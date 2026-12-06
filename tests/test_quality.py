"""
Unit tests for the fact_transaction data quality checks and the local Silver build.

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

from build_silver import FACT_FILE, REPORT_FILE, build_silver, write_outputs  # noqa: E402
from sentinelbank.canonical import combine, map_ibm_aml, map_paysim  # noqa: E402
from sentinelbank.quality import DataQualityError, assert_quality, check_fact_transaction  # noqa: E402
from test_canonical import IBM_CSV, PAYSIM_CSV, read  # noqa: E402


def clean_fact() -> pd.DataFrame:
    return combine(map_ibm_aml(read(IBM_CSV)), map_paysim(read(PAYSIM_CSV)))


def failed(df: pd.DataFrame) -> dict[str, int]:
    report = check_fact_transaction(df)
    return dict(zip(report.loc[~report["passed"], "check"], report.loc[~report["passed"], "failed_rows"]))


class QualityChecksTest(unittest.TestCase):
    def test_clean_data_passes_every_check(self):
        report = check_fact_transaction(clean_fact())
        self.assertEqual(len(report), 31)
        self.assertTrue(report["passed"].all(), report[~report["passed"]])

    def test_duplicate_ids_and_negative_amounts_are_caught(self):
        fact = clean_fact()
        fact.loc[1, "transaction_id"] = fact.loc[0, "transaction_id"]
        fact.loc[2, "amount_sent"] = -5.0
        self.assertEqual(failed(fact), {"transaction_id is unique": 2, "amounts are not negative": 1})

    def test_per_source_null_rules_are_enforced(self):
        fact = clean_fact()
        fact.loc[0, "payer_balance_before"] = 100.0           # IBM rows have no balances
        fact.loc[3, "payee_balance_after"] = 0.0              # PaySim row 1 pays a merchant
        fact.loc[4, "is_flagged_by_source"] = pd.NA           # PaySim always has the flag
        self.assertEqual(failed(fact), {
            "IBM rows have no balances": 1,
            "merchant payee balances are null": 1,
            "source flag only on PaySim": 1,
        })

    def test_schema_problem_is_one_failed_check(self):
        report = check_fact_transaction(clean_fact().drop(columns="channel"))
        self.assertEqual(report["check"].tolist(), ["schema matches canonical model"])
        self.assertFalse(report.loc[0, "passed"])

    def test_assert_quality_stops_a_bad_load(self):
        fact = clean_fact()
        fact.loc[0, "currency_sent"] = "usd"
        with self.assertRaisesRegex(DataQualityError, "currency is a 3-letter code"):
            assert_quality(fact)


class BuildSilverTest(unittest.TestCase):
    def test_sample_builds_and_writes_outputs(self):
        with tempfile.TemporaryDirectory() as tmp, redirect_stdout(StringIO()):
            ibm, paysim = Path(tmp, "ibm.csv"), Path(tmp, "paysim.csv")
            ibm.write_text(IBM_CSV, encoding="utf-8")
            paysim.write_text(PAYSIM_CSV, encoding="utf-8")

            fact, report = build_silver(ibm, paysim)
            out = write_outputs(fact, report, Path(tmp, "silver"))

            self.assertEqual(len(fact), 6)
            self.assertTrue(report["passed"].all())
            self.assertEqual(len(pd.read_csv(out / FACT_FILE)), 6)
            self.assertEqual(len(pd.read_csv(out / REPORT_FILE)), 31)


if __name__ == "__main__":
    unittest.main()
