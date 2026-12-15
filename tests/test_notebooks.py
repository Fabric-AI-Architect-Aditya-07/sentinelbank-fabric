"""
Run the Fabric notebooks (ADR-009) locally against a temporary Lakehouse and
compare their Delta tables with the batch build.

    python -m unittest discover -s tests -v
"""

from __future__ import annotations

import json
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

import run_notebooks  # noqa: E402
from build_silver import DEFAULT_IBM, build_silver  # noqa: E402
from sentinelbank.canonical import conform  # noqa: E402
from sentinelbank.gold import GOLD_ALERT_COLUMNS, GOLD_FACT_COLUMNS  # noqa: E402
from sentinelbank.lakehouse import Lakehouse  # noqa: E402
from sentinelbank.notebook import parse_cells, run_notebook  # noqa: E402


class NotebookFormatTest(unittest.TestCase):
    def test_every_notebook_is_a_fabric_item(self):
        folders = sorted(run_notebooks.NOTEBOOKS.glob("*.Notebook"))
        self.assertEqual([f.name.removesuffix(".Notebook") for f in folders], run_notebooks.ORDER)
        ids = set()
        for folder in folders:
            platform = json.loads((folder / ".platform").read_text(encoding="utf-8"))
            self.assertEqual(platform["metadata"], {"type": "Notebook", "displayName": folder.stem})
            ids.add(platform["config"]["logicalId"])
            cells = parse_cells((folder / "notebook-content.py").read_text(encoding="utf-8"))
            self.assertEqual([k for k, _ in cells], ["MARKDOWN", "CELL", "CELL", "CELL"])
            self.assertTrue(cells[1][1].startswith("%pip install /lakehouse/default/Files/packages/sentinelbank-0.1.0-"))
            self.assertTrue(cells[2][1].startswith("# Parameters"))
        self.assertEqual(len(ids), len(folders))

    def test_wheel_version_matches_the_install_cell(self):
        version = next(l for l in (ROOT / "pyproject.toml").read_text(encoding="utf-8").splitlines() if l.startswith("version"))
        self.assertEqual(version, 'version = "0.1.0"')

    def test_unknown_parameter_is_an_error(self):
        with self.assertRaisesRegex(ValueError, "Not parameters"):
            run_notebook(run_notebooks.NOTEBOOKS / "02_silver_transform.Notebook", {"LAKEHOUSE": "x"})


class NotebookRunTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        root = Path(cls.tmp.name)
        with redirect_stdout(StringIO()):
            run_notebooks.run_all(root, ROOT / DEFAULT_IBM)
            run_notebooks.run_all(root, ROOT / DEFAULT_IBM)   # a second run must not duplicate anything
            cls.batch, _ = build_silver(ROOT / DEFAULT_IBM)
        cls.lake = Lakehouse(root)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_bronze_is_not_duplicated_by_a_rerun(self):
        self.assertEqual(len(self.lake.read("bronze_ibm_aml")), len(self.batch))

    def test_silver_equals_the_batch_build(self):
        pd.testing.assert_frame_equal(conform(self.lake.read("silver_fact_transaction")), self.batch)
        self.assertTrue(self.lake.read("silver_dq_report")["passed"].all())

    def test_gold_tables(self):
        alerts = self.lake.read("gold_fact_alert")
        self.assertEqual(list(alerts.columns), GOLD_ALERT_COLUMNS)
        self.assertEqual((len(alerts), int(alerts["is_suspicious"].sum())), (1_440, 25))
        self.assertEqual(list(self.lake.read("gold_fact_transaction").columns), GOLD_FACT_COLUMNS)
        tables = sorted(p.name for p in (Path(self.tmp.name) / "Tables").iterdir())
        self.assertEqual([t for t in tables if t.startswith("gold_")], [
            "gold_dim_currency", "gold_dim_date", "gold_dim_party", "gold_dim_rule",
            "gold_fact_alert", "gold_fact_alert_transaction", "gold_fact_transaction",
        ])


if __name__ == "__main__":
    unittest.main()
