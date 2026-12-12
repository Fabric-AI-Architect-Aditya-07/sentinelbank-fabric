"""
Unit tests for the copilot case data (ADR-007): scope, limits, explanations,
and that the ground-truth label never leaves the server.

    python -m unittest discover -s tests -v
"""

from __future__ import annotations

import json
import math
import sys
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from build_silver import DEFAULT_IBM, build_silver  # noqa: E402
from sentinelbank.copilot.cases import MAX_ALERTS, MAX_TRANSACTIONS, CaseStore, NotFound, Scope  # noqa: E402

_FACT = None


def sample_store(scope: str) -> CaseStore:
    global _FACT
    if _FACT is None:
        with redirect_stdout(StringIO()):
            _FACT, _ = build_silver(str(ROOT / DEFAULT_IBM), None)
    return CaseStore.build(_FACT, Scope.parse(scope))


class ScopeTest(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(Scope.parse("all"), Scope())
        self.assertEqual(Scope.parse(" Wallets "), Scope(banks=frozenset(), wallets=True))
        self.assertEqual(Scope.parse("10, 70"), Scope(banks=frozenset({10, 70}), wallets=False))
        for bad in ("", "  ", "everyone", "10,x"):
            with self.assertRaises(ValueError, msg=bad):
                Scope.parse(bad)


class CaseStoreTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.store = sample_store("all")
        cls.banks = sample_store("10,70")
        cls.top = cls.store.list_alerts(date="2022-09-08", limit=1)["alerts"][0]

    def test_queue_is_in_rank_order_and_capped(self):
        queue = self.store.list_alerts(date="2022-09-08", limit=500)
        self.assertEqual(len(queue["alerts"]), MAX_ALERTS)
        self.assertGreater(queue["total_alerts"], MAX_ALERTS)
        self.assertEqual([a["rank"] for a in queue["alerts"]], list(range(1, MAX_ALERTS + 1)))
        self.assertEqual(self.store.list_alerts(limit=0)["date"], "2022-09-11")   # latest day, at least one row
        self.assertEqual(len(self.store.list_alerts(limit=0)["alerts"]), 1)

    def test_rule_filter(self):
        queue = self.store.list_alerts(date="2022-09-08", rule_id="FAN_IN", limit=50)
        self.assertTrue(queue["alerts"])
        self.assertEqual({a["rule_id"] for a in queue["alerts"]}, {"FAN_IN"})
        with self.assertRaisesRegex(NotFound, "Unknown rule"):
            self.store.list_alerts(rule_id="SMURFING")

    def test_case_is_complete_and_bounded(self):
        case = self.store.get_alert(self.top["alert_id"])
        self.assertEqual(case["rule"]["rule_id"], case["alert"]["rule_id"])
        self.assertEqual(case["party"]["party_key"], case["alert"]["party_key"])
        self.assertEqual(case["transactions_total"], case["alert"]["txn_count"])
        self.assertLessEqual(len(case["transactions"]), MAX_TRANSACTIONS)
        self.assertTrue(case["transactions"][0]["is_top_transaction"])
        self.assertEqual(case["score_reasons"]["transaction_id"], case["alert"]["ml_top_transaction_id"])
        self.assertAlmostEqual(case["score_reasons"]["score"], case["alert"]["ml_score"], places=3)

    def test_reasons_are_the_model_contributions(self):
        reasons = self.store.get_alert(self.top["alert_id"])["score_reasons"]
        self.assertTrue(reasons["raised_by"])
        self.assertTrue(all(r["contribution"] > 0 for r in reasons["raised_by"]))
        self.assertTrue(all(r["contribution"] < 0 for r in reasons["lowered_by"]))
        ups = [r["contribution"] for r in reasons["raised_by"]]
        self.assertEqual(ups, sorted(ups, reverse=True))
        for r in reasons["raised_by"] + reasons["lowered_by"]:
            self.assertTrue(r["meaning"])
            self.assertFalse(r["feature"].startswith("log_"))

    def test_party_profile(self):
        party = self.store.get_party(self.top["party_key"])
        self.assertIn(self.top["alert_id"], [a["alert_id"] for a in party["alerts"]])
        self.assertEqual(party["source_system"], "IBM_AML")

    def test_label_never_leaves_the_server(self):
        top = self.store.get_alert(self.top["alert_id"])
        outputs = [
            self.store.list_alerts(date="2022-09-08", limit=50), top,
            self.store.get_party(self.top["party_key"]),
            self.store.explain_transaction(top["transactions"][-1]["transaction_id"]),
        ]
        text = json.dumps(outputs)
        for word in ("is_suspicious", "is_holdout"):
            self.assertNotIn(word, text)

    def test_outputs_are_plain_json(self):
        text = json.dumps(self.store.get_alert(self.top["alert_id"]), allow_nan=False)
        self.assertNotIn("NaN", text)

    def test_bank_scope_hides_other_banks_as_not_found(self):
        self.assertEqual(len(self.banks.alerts), 206)
        self.assertTrue(set(self.banks.parties["bank_id"]) <= {10, 70})
        outside = self.store.alerts[~self.store.alerts["party_key"].isin(self.banks.parties.index)].iloc[0]
        with self.assertRaisesRegex(NotFound, "No alert"):
            self.banks.get_alert(outside["alert_id"])
        with self.assertRaisesRegex(NotFound, "No party"):
            self.banks.get_party(outside["party_key"])
        with self.assertRaisesRegex(NotFound, "No alerted transaction"):
            self.banks.explain_transaction(outside["ml_top_transaction_id"])
        inside = self.banks.list_alerts(date="2022-09-01", limit=50)["alerts"]
        self.assertTrue(inside)
        self.assertTrue(all(a["party_key"].split(":")[1] in {"10", "70"} for a in inside))

    def test_wallet_scope_sees_no_bank_alerts(self):
        wallets = sample_store("wallets")
        self.assertEqual(wallets.list_alerts(), {"date": None, "total_alerts": 0, "alerts": []})


class UnknownIdsTest(unittest.TestCase):
    def test_unknown_ids(self):
        store = CaseStoreTest.store if hasattr(CaseStoreTest, "store") else sample_store("all")
        for call, arg in ((store.get_alert, "ALR-x"), (store.get_party, "IBM:0:x"), (store.explain_transaction, "IBM-x")):
            with self.assertRaises(NotFound):
                call(arg)
        self.assertTrue(math.isfinite(store.explain_transaction(store.alerts.iloc[0]["ml_top_transaction_id"])["score"]))


if __name__ == "__main__":
    unittest.main()
