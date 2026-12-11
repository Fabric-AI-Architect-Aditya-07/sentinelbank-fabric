"""
Build the Gold star schema locally, with no Fabric or Azure needed.

Builds Silver in memory from the source files (same steps and data quality
checks as build_silver.py), ranks the rule alerts with the ML model
(rerank_alerts.py), then writes one CSV per Gold table.

Output (git-ignored):
    data/gold/dim_date.csv
    data/gold/dim_currency.csv
    data/gold/dim_party.csv.gz
    data/gold/fact_transaction.csv.gz
    data/gold/dim_rule.csv
    data/gold/fact_alert.csv.gz
    data/gold/fact_alert_transaction.csv.gz

Usage (PowerShell):
    python scripts/build_gold.py                                  # IBM AML sample only
    python scripts/build_gold.py --paysim data/raw/PaySim.csv     # add PaySim
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from build_silver import DEFAULT_IBM, build_silver  # noqa: E402
from rerank_alerts import DEFAULT_TRAIN_UNTIL, rank_alerts  # noqa: E402
from sentinelbank.fx import implied_usd_rates  # noqa: E402
from sentinelbank.gold import build_gold, build_gold_alerts  # noqa: E402

DEFAULT_OUT = "data/gold"
SMALL_TABLES = {"dim_date", "dim_currency", "dim_rule"}  # written uncompressed


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--ibm", default=DEFAULT_IBM, help="IBM AML transactions CSV ('' to skip)")
    parser.add_argument("--paysim", default=None, help="PaySim CSV (optional)")
    parser.add_argument("--train-until", default=DEFAULT_TRAIN_UNTIL, help="Last training day for the alert model, YYYY-MM-DD")
    parser.add_argument("--out", default=DEFAULT_OUT, help="Output folder")
    args = parser.parse_args(argv)

    silver, _ = build_silver(args.ibm or None, args.paysim)
    tables = build_gold(silver)
    ranked, links, _ = rank_alerts(silver, args.train_until)
    tables.update(build_gold_alerts(silver, ranked, links, implied_usd_rates(silver)))

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    for name, frame in tables.items():
        path = out / (f"{name}.csv" if name in SMALL_TABLES else f"{name}.csv.gz")
        frame.to_csv(path, index=False, date_format="%Y-%m-%d %H:%M:%S")
        print(f"  {name:<22} {len(frame):>9,} rows -> {path}")


if __name__ == "__main__":
    main()
