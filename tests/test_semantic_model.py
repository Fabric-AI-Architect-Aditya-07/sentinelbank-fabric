"""
Unit tests for the semantic model checks (ADR-006): the real model passes, and
each kind of mistake is caught on a copy of it.

    python -m unittest discover -s tests -v
"""

from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from check_semantic_model import DDL, MODEL  # noqa: E402
from sentinelbank.gold import GOLD_ALERT_COLUMNS, GOLD_ALERT_TXN_COLUMNS, GOLD_FACT_COLUMNS  # noqa: E402
from sentinelbank.semantic_model import check_model, parse_ddl, parse_tmdl  # noqa: E402


class SemanticModelTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.model = Path(tmp.name, "m")
        shutil.copytree(MODEL, self.model)

    def edit(self, file: str, old: str, new: str) -> list[str]:
        path = self.model / "definition" / file
        text = path.read_text(encoding="utf-8")
        self.assertIn(old, text)
        path.write_text(text.replace(old, new), encoding="utf-8")
        return check_model(self.model, DDL)

    def assertProblem(self, problems: list[str], expected: str):
        self.assertTrue(any(expected in p for p in problems), problems)

    def test_the_model_is_sound(self):
        self.assertEqual(check_model(MODEL, DDL), [])

    def test_ddl_matches_the_pandas_gold_build(self):
        schema = parse_ddl("\n".join(p.read_text(encoding="utf-8") for p in DDL))
        self.assertEqual(list(schema["fact_transaction"]), GOLD_FACT_COLUMNS)
        self.assertEqual(list(schema["fact_alert"]), GOLD_ALERT_COLUMNS)
        self.assertEqual(list(schema["fact_alert_transaction"]), GOLD_ALERT_TXN_COLUMNS)

    def test_renamed_column(self):
        problems = self.edit("tables/fact_alert.tmdl", "column ml_score", "column score")
        self.assertProblem(problems, "fact_alert[ml_score]: only in the DDL")
        self.assertProblem(problems, "measure Highest ML Score: unknown column fact_alert[ml_score]")

    def test_wrong_type(self):
        self.assertProblem(self.edit("tables/fact_alert.tmdl", "dataType: double", "dataType: decimal"), "expected double")

    def test_unknown_measure_in_multi_line_dax(self):
        problems = self.edit("tables/fact_alert.tmdl", "\t[Held-out Suspicious Alerts]\n\t\t\t)", "\t[Nope]\n\t\t\t)")
        self.assertProblem(problems, "measure Held-out Top 10 Recall: unknown measure [Nope]")

    def test_relationship_must_end_on_a_key(self):
        self.assertProblem(self.edit("relationships.tmdl", "dim_party.party_key", "dim_party.account_id"), "is not the primary key")

    def test_second_filter_path(self):
        extra = "\n\nrelationship extra\n\tfromColumn: fact_alert_transaction.counterparty_key\n\ttoColumn: dim_party.party_key\n"
        self.assertProblem(
            self.edit("relationships.tmdl", "toColumn: fact_alert.alert_id", "toColumn: fact_alert.alert_id" + extra),
            "2 filter paths from dim_party to fact_alert_transaction",
        )

    def test_role_filter_with_unknown_column(self):
        problems = self.edit("roles/Bank Investigator.tmdl", "VALUES(security_user_bank[bank_id])", "VALUES(security_user_bank[bank])")
        self.assertProblem(problems, "role Bank Investigator: unknown column security_user_bank[bank]")

    def test_label_must_stay_hidden_from_investigators(self):
        problems = self.edit("roles/Wallet Investigator.tmdl", "is_suspicious = none", "is_suspicious = read")
        self.assertProblem(problems, "role Wallet Investigator: fact_alert[is_suspicious] is visible")

    def test_label_measure_outside_the_evaluation_folder(self):
        # Reads the label only through another measure.
        problems = self.edit("tables/fact_alert.tmdl", "displayFolder: Model evaluation", "displayFolder: Triage")
        self.assertProblem(problems, "measure Held-out Alert Precision: reads a hidden column")

    def test_space_indentation_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "tabs"):
            parse_tmdl("table x\n    column y\n")


if __name__ == "__main__":
    unittest.main()
