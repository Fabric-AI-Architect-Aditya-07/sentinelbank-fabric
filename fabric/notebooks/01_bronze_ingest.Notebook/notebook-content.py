# Fabric notebook source

# METADATA ********************

# META {
# META   "kernel_info": {
# META     "name": "jupyter",
# META     "jupyter_kernel_name": "python3.11"
# META   },
# META   "dependencies": {}
# META }

# MARKDOWN ********************

# # Bronze: land the source files as Delta
# 
# Reads the raw CSV files from the Lakehouse `Files/raw/` folder and writes them to `bronze_*` tables: every column as text, plus `_source_file`, `_row_number` and `_ingested_at`. Re-running a file replaces only that file's rows (ADR-009).
# 
# Attach the SentinelBank Lakehouse as the default Lakehouse before running.

# CELL ********************

%pip install /lakehouse/default/Files/packages/sentinelbank-0.1.0-py3-none-any.whl --no-deps --quiet

# METADATA ********************

# META {
# META   "language": "python",
# META   "language_group": "jupyter_python"
# META }

# CELL ********************

# Parameters
LAKEHOUSE_ROOT = "/lakehouse/default"
IBM_FILE = "Files/raw/HI-Small_Trans.csv"   # "" to skip
PAYSIM_FILE = ""                             # e.g. "Files/raw/PaySim.csv"

# METADATA ********************

# META {
# META   "language": "python",
# META   "language_group": "jupyter_python"
# META }

# CELL ********************

from pathlib import Path

import pandas as pd

from sentinelbank.lakehouse import Lakehouse, bronze

lake = Lakehouse(LAKEHOUSE_ROOT)
for source, file in (("ibm_aml", IBM_FILE), ("paysim", PAYSIM_FILE)):
    if not file:
        continue
    name = Path(file).name
    if "'" in name:
        raise ValueError(f"File name may not contain a quote: {name}")
    raw = pd.read_csv(Path(LAKEHOUSE_ROOT) / file, dtype=str)
    lake.write(f"bronze_{source}", bronze(raw, name), predicate=f"_source_file = '{name}'")
    print(f"bronze_{source}: {len(raw):,} rows from {name}")

# METADATA ********************

# META {
# META   "language": "python",
# META   "language_group": "jupyter_python"
# META }
