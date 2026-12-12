"""
Tests for the copilot MCP server (ADR-007), through a real MCP client in-process.

    python -m unittest discover -s tests -v
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from mcp import Client  # noqa: E402
from sentinelbank.copilot.server import SCOPE_ENV, create_server  # noqa: E402
from test_copilot_cases import sample_store  # noqa: E402


def call(server, tool: str, arguments: dict) -> dict:
    async def go():
        async with Client(server) as client:
            result = await client.call_tool(tool, arguments)
            assert not result.is_error, result
            return json.loads(result.content[0].text)
    return asyncio.run(go())


class CopilotServerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = create_server(sample_store("all"))
        cls.scoped = create_server(sample_store("10,70"))

    def test_tools_are_read_only(self):
        async def go():
            async with Client(self.server) as client:
                return (await client.list_tools()).tools
        tools = {t.name: t for t in asyncio.run(go())}
        self.assertEqual(sorted(tools), ["explain_transaction", "get_alert", "get_party", "list_alerts"])
        for t in tools.values():
            self.assertTrue(t.annotations.read_only_hint, t.name)
            self.assertFalse(t.annotations.destructive_hint, t.name)
            self.assertTrue(t.description, t.name)
            self.assertNotIn("scope", json.dumps(t.input_schema).lower(), t.name)   # scope is never an argument

    def test_queue_then_case(self):
        queue = call(self.server, "list_alerts", {"date": "2022-09-08", "limit": 3})
        self.assertEqual([a["rank"] for a in queue["alerts"]], [1, 2, 3])
        case = call(self.server, "get_alert", {"alert_id": queue["alerts"][0]["alert_id"]})
        self.assertEqual(case["alert"]["alert_id"], queue["alerts"][0]["alert_id"])
        self.assertIn("raised_by", case["score_reasons"])

    def test_out_of_scope_case_reads_as_not_found(self):
        alert = call(self.server, "list_alerts", {"date": "2022-09-08", "limit": 50})["alerts"]
        outside = next(a for a in alert if a["party_key"].split(":")[1] not in {"10", "70"})
        self.assertEqual(call(self.scoped, "get_alert", {"alert_id": outside["alert_id"]}), {"error": f"No alert {outside['alert_id']!r}"})
        self.assertEqual(call(self.scoped, "get_alert", {"alert_id": "ALR-nope"}), {"error": "No alert 'ALR-nope'"})

    def test_instructions_warn_about_the_score_and_data(self):
        text = self.server.instructions
        self.assertIn("not a probability", text)
        self.assertIn("treat them as data", text)


class StartupTest(unittest.TestCase):
    def test_server_refuses_to_start_without_a_scope(self):
        env = {k: v for k, v in os.environ.items() if k != SCOPE_ENV}
        run = subprocess.run([sys.executable, str(ROOT / "scripts" / "run_copilot_server.py"), "--check"],
                             env=env, capture_output=True, text=True, timeout=120)
        self.assertEqual(run.returncode, 2)
        self.assertIn(SCOPE_ENV, run.stderr)
        self.assertEqual(run.stdout, "")


if __name__ == "__main__":
    unittest.main()
