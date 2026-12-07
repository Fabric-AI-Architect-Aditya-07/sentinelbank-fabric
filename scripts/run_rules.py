"""
Run the rules-only detection baseline locally (ADR-003), with no Fabric needed.

Builds Silver in memory from the source files (same steps and data quality
checks as build_silver.py), runs the detection rules and scores them against
the ground-truth label.

Output (git-ignored):
    data/alerts/alerts.csv.gz          one row per alert
    data/alerts/baseline_metrics.csv   per-rule and overall scores
    data/alerts/fx_rates.csv           USD rates used (load into the KQL FxRates table)

Usage (PowerShell):
    python scripts/run_rules.py                                  # IBM AML sample only
    python scripts/run_rules.py --paysim data/raw/PaySim.csv     # add PaySim
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from build_silver import DEFAULT_IBM, build_silver  # noqa: E402
from sentinelbank.fx import implied_usd_rates  # noqa: E402
from sentinelbank.rules import evaluate_by_rule, run_rules  # noqa: E402

DEFAULT_OUT = "data/alerts"


def main(argv: list[str] | None = None) -> pd.DataFrame:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--ibm", default=DEFAULT_IBM, help="IBM AML transactions CSV ('' to skip)")
    parser.add_argument("--paysim", default=None, help="PaySim CSV (optional)")
    parser.add_argument("--out", default=DEFAULT_OUT, help="Output folder")
    args = parser.parse_args(argv)

    fact, _ = build_silver(args.ibm or None, args.paysim)
    rates = implied_usd_rates(fact)
    alerts, links = run_rules(fact, rates)
    metrics = evaluate_by_rule(links, fact)

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    alerts.to_csv(out / "alerts.csv.gz", index=False, date_format="%Y-%m-%d")
    metrics.to_csv(out / "baseline_metrics.csv", index=False)
    pd.DataFrame(sorted(rates.items()), columns=["currency_code", "rate_to_usd"]).to_csv(out / "fx_rates.csv", index=False)

    shown = metrics[["rule_id", "alerts", "alert_precision", "suspicious_caught", "suspicious_total", "suspicious_recall"]]
    print("Rules-only baseline:")
    print(shown.to_string(index=False, float_format=lambda v: f"{v:.3f}"))
    print(f"Written to {out}")
    return metrics


if __name__ == "__main__":
    main()
