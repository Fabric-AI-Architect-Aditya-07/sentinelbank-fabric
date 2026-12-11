"""
Check the Power BI semantic model against the Warehouse DDL (ADR-006).

Exit code 1 if a table, column, type, relationship, DAX reference or role does
not hold. Needs no Fabric, Power BI or data.

Usage (PowerShell):
    python scripts/check_semantic_model.py
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from sentinelbank.semantic_model import check_model  # noqa: E402

MODEL = ROOT / "powerbi" / "SentinelBank.SemanticModel"
DDL = sorted((ROOT / "sql" / "fabric-warehouse").glob("*.sql"))


def main() -> int:
    problems = check_model(MODEL, DDL)
    for p in problems:
        print(f"  {p}", file=sys.stderr)
    print(f"Semantic model: {len(problems)} problem(s)" if problems else "Semantic model matches the Warehouse DDL")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
