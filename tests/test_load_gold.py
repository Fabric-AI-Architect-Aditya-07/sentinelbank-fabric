"""
The Warehouse load script (ADR-009) must cover every Gold table with exactly
the Warehouse columns, read the tables the notebooks write, and stay out of
the deployment DDL.

    python -m unittest discover -s tests -v
"""

from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from sentinelbank.deploy import sql_batches  # noqa: E402
from sentinelbank.semantic_model import parse_ddl  # noqa: E402

WAREHOUSE = ROOT / "sql" / "fabric-warehouse"
LOAD = WAREHOUSE / "load" / "load_gold.sql"
NOT_LOADED = {"security_user_bank"}   # filled per environment, never from the Lakehouse


class LoadGoldTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.schema = parse_ddl("\n".join(p.read_text(encoding="utf-8") for p in sorted(WAREHOUSE.glob("*.sql"))))
        cls.text = LOAD.read_text(encoding="utf-8")
        cls.inserts = {
            m[1]: (m[2], m[3], m[4])
            for m in re.finditer(r"INSERT INTO gold\.(\w+) \(([^)]*)\)\nSELECT ([^\n]*)\nFROM \[SentinelBank_Lakehouse\]\.\[dbo\]\.\[(\w+)\];", cls.text)
        }

    def test_every_gold_table_is_loaded_with_its_columns(self):
        self.assertEqual(set(self.inserts), set(self.schema) - NOT_LOADED)
        for table, (target, select, source) in self.inserts.items():
            columns = [c.strip(" []") for c in target.split(",")]
            self.assertEqual(columns, list(self.schema[table]), table)
            self.assertEqual(target, select, table)
            self.assertEqual(source, f"gold_{table}")

    def test_one_transaction_that_empties_before_loading(self):
        self.assertTrue(self.text.split("*/", 1)[1].strip().startswith("BEGIN TRANSACTION;"))
        self.assertTrue(self.text.rstrip().endswith("COMMIT TRANSACTION;"))
        deletes = re.findall(r"DELETE FROM gold\.(\w+);", self.text)
        self.assertEqual(set(deletes), set(self.inserts))
        self.assertLess(self.text.rindex("DELETE FROM"), self.text.index("INSERT INTO"))
        self.assertNotIn("security_user_bank", self.text.split("*/", 1)[1])

    def test_not_part_of_the_deployment_ddl(self):
        self.assertNotIn(LOAD, sorted(WAREHOUSE.glob("*.sql")))
        self.assertEqual(len(sql_batches(self.text)), 1)


if __name__ == "__main__":
    unittest.main()
