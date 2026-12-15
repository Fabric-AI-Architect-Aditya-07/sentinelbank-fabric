"""
Run the Fabric notebooks locally, in order, against a local Lakehouse folder
(ADR-009): Bronze → Silver → Gold as real Delta tables.

The sample (or --ibm / --paysim files) is copied into <lakehouse>/Files/raw/
first, as it would be uploaded in Fabric.

Output (git-ignored):
    data/lakehouse/Tables/bronze_*, silver_*, gold_*

Usage (PowerShell):
    python scripts/run_notebooks.py
    python scripts/run_notebooks.py --lakehouse data/lakehouse-full --ibm data/raw/HI-Small_Trans.csv
"""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from sentinelbank.notebook import run_notebook  # noqa: E402

NOTEBOOKS = ROOT / "fabric" / "notebooks"
ORDER = ["01_bronze_ingest", "02_silver_transform", "03_gold_build"]
DEFAULT_IBM = ROOT / "data" / "sample" / "aml_trans_sample.csv"


def run_all(lakehouse: Path, ibm: Path | None, paysim: Path | None = None) -> dict[str, dict]:
    raw = lakehouse / "Files" / "raw"
    raw.mkdir(parents=True, exist_ok=True)
    files = {}
    for key, source in (("IBM_FILE", ibm), ("PAYSIM_FILE", paysim)):
        if source:
            shutil.copy(source, raw / Path(source).name)
            files[key] = f"Files/raw/{Path(source).name}"
        else:
            files[key] = ""
    results = {}
    for name in ORDER:
        params = {"LAKEHOUSE_ROOT": str(lakehouse), **(files if name == "01_bronze_ingest" else {})}
        print(f"== {name}")
        results[name] = run_notebook(NOTEBOOKS / f"{name}.Notebook", params)
    return results


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--lakehouse", default="data/lakehouse", help="Local Lakehouse folder")
    parser.add_argument("--ibm", default=str(DEFAULT_IBM), help="IBM AML transactions CSV ('' to skip)")
    parser.add_argument("--paysim", default=None, help="PaySim CSV (optional)")
    args = parser.parse_args(argv)
    run_all(Path(args.lakehouse), Path(args.ibm) if args.ibm else None, Path(args.paysim) if args.paysim else None)


if __name__ == "__main__":
    main()
