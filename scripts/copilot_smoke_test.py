"""
End-to-end check of the copilot MCP server (ADR-007) over its real stdio
transport: starts run_copilot_server.py as a subprocess, as Claude Desktop
would, lists the tools, then opens the top case of a day.

Exit code 1 if anything is missing.

Usage (PowerShell):
    python scripts/copilot_smoke_test.py
    python scripts/copilot_smoke_test.py --scope 10,70 --date 2022-09-01
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

from mcp import Client
from mcp.client.stdio import StdioServerParameters

ROOT = Path(__file__).resolve().parents[1]
EXPECTED_TOOLS = ["explain_transaction", "get_alert", "get_party", "list_alerts"]


async def smoke(scope: str, date: str) -> list[str]:
    params = StdioServerParameters(
        command=sys.executable,
        args=[str(ROOT / "scripts" / "run_copilot_server.py")],
        env={**os.environ, "SENTINELBANK_COPILOT_SCOPE": scope},
        cwd=str(ROOT),
    )
    problems = []
    async with Client(params, read_timeout_seconds=120) as client:
        tools = sorted(t.name for t in (await client.list_tools()).tools)
        if tools != EXPECTED_TOOLS:
            problems.append(f"tools {tools}, expected {EXPECTED_TOOLS}")

        async def tool(name: str, args: dict) -> dict:
            result = await client.call_tool(name, args)
            return json.loads(result.content[0].text)

        queue = await tool("list_alerts", {"date": date, "limit": 1})
        if not queue.get("alerts"):
            return problems + [f"no alerts on {date} for scope {scope!r}"]
        case = await tool("get_alert", {"alert_id": queue["alerts"][0]["alert_id"]})
        reasons = case.get("score_reasons", {})
        print(f"{queue['total_alerts']} alerts on {date}; top case {case['alert']['alert_id']}: "
              f"{case['rule']['name']} by {case['party']['party_key']}, {case['transactions_total']} transactions, "
              f"score {case['alert']['ml_score']:.3f}")
        for r in reasons.get("raised_by", []):
            print(f"  raised by: {r['meaning']} = {r['value']} ({r['contribution']:+.2f})")
        if not reasons.get("raised_by"):
            problems.append("top case has no score reasons")
        if "is_suspicious" in json.dumps([queue, case]):
            problems.append("the label reached the client")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--scope", default="all", help="all | wallets | bank IDs such as 10,70")
    parser.add_argument("--date", default="2022-09-08", help="Day whose queue to open, YYYY-MM-DD")
    args = parser.parse_args(argv)

    problems = asyncio.run(smoke(args.scope, args.date))
    for p in problems:
        print(f"  {p}", file=sys.stderr)
    print("Copilot MCP server works over stdio" if not problems else "Copilot smoke test failed")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
