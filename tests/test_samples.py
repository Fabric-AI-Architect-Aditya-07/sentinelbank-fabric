"""
Checks on the committed sample data. They need no database and no raw files,
so they run in CI on every push.

    python -m unittest discover -s tests -v
"""

from __future__ import annotations

import csv
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from seed_core_banking import build_tables, validate  # noqa: E402

ACCOUNTS = ROOT / "data" / "sample" / "aml_accounts_sample.csv"
TRANS = ROOT / "data" / "sample" / "aml_trans_sample.csv"

TRANS_HEADER = [
    "Timestamp", "From Bank", "Account", "To Bank", "Account",
    "Amount Received", "Receiving Currency", "Amount Paid",
    "Payment Currency", "Payment Format", "Is Laundering",
]


class AccountsSampleTest(unittest.TestCase):
    """The accounts sample splits cleanly into the Azure SQL core tables."""

    @classmethod
    def setUpClass(cls):
        cls.bank, cls.entity, cls.account = build_tables(str(ACCOUNTS))

    def test_keys_are_valid(self):
        validate(self.bank, self.entity, self.account)  # raises on any key problem

    def test_row_counts(self):
        self.assertEqual(len(self.bank), 3_781)
        self.assertEqual(len(self.entity), 7_733)
        self.assertEqual(len(self.account), 10_000)

    def test_values_fit_schema_columns(self):
        # Column sizes from sql/azure-sql/01_schema.sql
        limits = [
            (self.bank, "bank_name", 100), (self.bank, "bank_country", 60),
            (self.entity, "entity_id", 20), (self.entity, "entity_name", 100),
            (self.entity, "entity_type", 40), (self.account, "account_number", 20),
        ]
        for frame, col, limit in limits:
            with self.subTest(column=col):
                self.assertLessEqual(frame[col].dropna().str.len().max(), limit)


class TransactionsSampleTest(unittest.TestCase):
    """The transactions sample stays joinable to the accounts sample."""

    @classmethod
    def setUpClass(cls):
        with open(ACCOUNTS, newline="", encoding="utf-8") as f:
            cls.keys = {(int(r["Bank ID"]), r["Account Number"].strip()) for r in csv.DictReader(f)}
        with open(TRANS, newline="", encoding="utf-8") as f:
            reader = csv.reader(f)
            cls.header = next(reader)
            cls.rows = list(reader)

    def test_header_matches_raw_format(self):
        self.assertEqual(self.header, TRANS_HEADER)

    def test_row_count(self):
        self.assertEqual(len(self.rows), 176_402)

    def test_every_row_touches_a_sample_account(self):
        orphans = [
            r for r in self.rows
            if (int(r[1]), r[2]) not in self.keys and (int(r[3]), r[4]) not in self.keys
        ]
        self.assertEqual(orphans, [])

    def test_laundering_label(self):
        labels = {r[10] for r in self.rows}
        self.assertLessEqual(labels, {"0", "1"})
        self.assertEqual(sum(r[10] == "1" for r in self.rows), 168)


if __name__ == "__main__":
    unittest.main()
