"""
Build silver.fact_transaction locally from the source files, with no Fabric or
Azure needed. Maps each source to the canonical model (ADR-002), runs the data
quality checks and writes the table plus the check report.

Output (git-ignored):
    data/silver/fact_transaction.csv.gz
    data/silver/dq_report.csv

Usage (PowerShell):
    python scripts/build_silver.py                                  # IBM AML sample only
    python scripts/build_silver.py --paysim data/raw/PaySim.csv     # add PaySim
    python scripts/build_silver.py --ibm data/raw/HI-Small_Trans.csv --out data/silver-full
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from sentinelbank.canonical import combine, map_ibm_aml, map_paysim  # noqa: E402
from sentinelbank.quality import assert_quality  # noqa: E402

DEFAULT_IBM = "data/sample/aml_trans_sample.csv"
DEFAULT_OUT = "data/silver"
FACT_FILE = "fact_transaction.csv.gz"
REPORT_FILE = "dq_report.csv"


def build_silver(ibm: str | Path | None, paysim: str | Path | None = None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Map the given sources, combine them and run the quality checks."""
    facts = []
    if ibm:
        facts.append(map_ibm_aml(pd.read_csv(ibm, dtype=str)))
    if paysim:
        facts.append(map_paysim(pd.read_csv(paysim, dtype=str)))
    if not facts:
        raise ValueError("Give at least one source file")
    fact = combine(*facts)
    report = assert_quality(fact, print)
    return fact, report


def write_outputs(fact: pd.DataFrame, report: pd.DataFrame, out_dir: str | Path) -> Path:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    fact.to_csv(out / FACT_FILE, index=False, date_format="%Y-%m-%d %H:%M:%S")
    report.to_csv(out / REPORT_FILE, index=False)
    return out


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--ibm", default=DEFAULT_IBM, help="IBM AML transactions CSV ('' to skip)")
    parser.add_argument("--paysim", default=None, help="PaySim CSV (optional)")
    parser.add_argument("--out", default=DEFAULT_OUT, help="Output folder")
    args = parser.parse_args(argv)

    fact, report = build_silver(args.ibm or None, args.paysim)
    out = write_outputs(fact, report, args.out)

    print(f"Rows by source  : {fact['source_system'].value_counts().to_dict()}")
    print(f"Suspicious rows : {int(fact['is_suspicious'].sum()):,}")
    print(f"Event range     : {fact['event_ts'].min()} to {fact['event_ts'].max()}")
    print(f"Written to {out / FACT_FILE} and {out / REPORT_FILE}")


if __name__ == "__main__":
    main()
