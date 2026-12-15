"""
Unit tests for the Delta table helpers (ADR-009), on real Delta tables in a temporary folder.

    python -m unittest discover -s tests -v
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from sentinelbank.canonical import combine, conform, map_ibm_aml, map_paysim  # noqa: E402
from sentinelbank.lakehouse import SOURCE_COLUMNS, Lakehouse, bronze, bronze_name, unbronze  # noqa: E402
from test_canonical import IBM_CSV, PAYSIM_CSV, read  # noqa: E402

AT = datetime(2026, 12, 15, 9, 30, tzinfo=timezone.utc)


class LakehouseTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.lake = Lakehouse(tmp.name)

    def test_bronze_names_are_safe_and_reversible(self):
        self.assertEqual(bronze_name("Account.1"), "account_1")
        self.assertEqual(bronze_name("Amount Received"), "amount_received")
        raw = read(IBM_CSV)
        self.assertEqual(list(raw.columns), SOURCE_COLUMNS["ibm_aml"])
        self.assertEqual(list(read(PAYSIM_CSV).columns), SOURCE_COLUMNS["paysim"])
        b = bronze(raw, "ibm.csv", AT)
        self.assertTrue(all(c.replace("_", "").isalnum() for c in b.columns))
        self.assertEqual(b["_row_number"].tolist(), list(range(1, len(raw) + 1)))
        self.assertEqual(b["_ingested_at"].iloc[0], pd.Timestamp("2026-12-15 09:30"))

    def test_reloading_a_file_replaces_only_its_rows(self):
        raw = read(IBM_CSV)
        for name in ("a.csv", "b.csv", "a.csv"):
            self.lake.write("bronze_ibm", bronze(raw, name, AT), predicate=f"_source_file = '{name}'")
        table = self.lake.read("bronze_ibm")
        self.assertEqual(table["_source_file"].value_counts().to_dict(), {"a.csv": len(raw), "b.csv": len(raw)})
        self.assertEqual(len(self.lake.history("bronze_ibm")), 3)

    def test_bronze_round_trip_gives_the_same_silver(self):
        sources = {"ibm_aml": (read(IBM_CSV), map_ibm_aml), "paysim": (read(PAYSIM_CSV), map_paysim)}
        for name, (raw, _) in sources.items():
            self.lake.write(f"bronze_{name}", bronze(raw, f"{name}.csv", AT))
        again = combine(*(m(unbronze(self.lake.read(f"bronze_{n}"), SOURCE_COLUMNS[n])) for n, (_, m) in sources.items()))
        expected = combine(*(m(raw) for raw, m in sources.values()))
        pd.testing.assert_frame_equal(again, expected)

    def test_silver_round_trip_through_delta(self):
        fact = combine(map_ibm_aml(read(IBM_CSV)), map_paysim(read(PAYSIM_CSV)))
        self.lake.write("silver_fact_transaction", fact)
        pd.testing.assert_frame_equal(conform(self.lake.read("silver_fact_transaction")), fact)

    def test_timestamps_are_utc_in_delta(self):
        from deltalake import DeltaTable

        self.lake.write("t", pd.DataFrame({"ts": pd.to_datetime(["2022-09-01 10:00"])}))
        field = DeltaTable(str(self.lake.path("t"))).schema().fields[0]
        self.assertEqual(str(field.type).lower().replace('"', ""), "primitivetype(timestamp)")
        self.assertEqual(self.lake.read("t")["ts"].iloc[0], pd.Timestamp("2022-09-01 10:00"))

    def test_bad_names_and_missing_tables(self):
        with self.assertRaises(ValueError):
            self.lake.path("x; drop")
        with self.assertRaises(FileNotFoundError):
            self.lake.read("nothing_here")
        with self.assertRaisesRegex(ValueError, "missing source columns"):
            unbronze(bronze(read(IBM_CSV), "a.csv", AT).drop(columns="account_1"), SOURCE_COLUMNS["ibm_aml"])


if __name__ == "__main__":
    unittest.main()
