"""
Start the investigator copilot MCP server (ADR-007) over stdio, for Claude
Desktop or any MCP client. Builds the case data from the sample at start-up.

The access scope comes only from the environment:
    SENTINELBANK_COPILOT_SCOPE=all        every alert (AML Manager)
    SENTINELBANK_COPILOT_SCOPE=wallets    PaySim wallets only
    SENTINELBANK_COPILOT_SCOPE=10,70      IBM banks 10 and 70 only
With no scope set the server refuses to start.

Usage (PowerShell):
    $env:SENTINELBANK_COPILOT_SCOPE = "all"; python scripts/run_copilot_server.py
    python scripts/run_copilot_server.py --check     # build, print a summary, exit
"""

from __future__ import annotations

import argparse
import contextlib
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from build_silver import DEFAULT_IBM, build_silver  # noqa: E402
from sentinelbank.copilot.cases import CaseStore, Scope  # noqa: E402
from sentinelbank.copilot.server import SCOPE_ENV, create_server  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--ibm", default=str(ROOT / DEFAULT_IBM), help="IBM AML transactions CSV ('' to skip)")
    parser.add_argument("--paysim", default=None, help="PaySim CSV (optional)")
    parser.add_argument("--check", action="store_true", help="Build the case data, print a summary and exit")
    args = parser.parse_args(argv)

    if not os.environ.get(SCOPE_ENV):
        print(f"Set {SCOPE_ENV} to 'all', 'wallets' or bank IDs like '10,70'.", file=sys.stderr)
        return 2
    scope = Scope.parse(os.environ[SCOPE_ENV])

    # stdout carries the MCP protocol: send build messages to stderr.
    with contextlib.redirect_stdout(sys.stderr):
        fact, _ = build_silver(args.ibm or None, args.paysim)
        store = CaseStore.build(fact, scope)
    print(f"Copilot case data: {len(store.alerts):,} alerts, {len(store.parties):,} parties in scope", file=sys.stderr)
    if args.check:
        return 0
    create_server(store).run("stdio")
    return 0


if __name__ == "__main__":
    sys.exit(main())
