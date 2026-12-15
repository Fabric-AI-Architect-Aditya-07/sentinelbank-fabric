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

# # Silver: canonical transactions with data quality checks
# 
# Maps every Bronze table to the canonical model (ADR-002), runs the 31 data quality checks and writes `silver_fact_transaction` and `silver_dq_report`. A failed check stops the notebook before anything is written.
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

# METADATA ********************

# META {
# META   "language": "python",
# META   "language_group": "jupyter_python"
# META }

# CELL ********************

from sentinelbank.canonical import map_ibm_aml, map_paysim
from sentinelbank.lakehouse import SOURCE_COLUMNS, Lakehouse, unbronze
from sentinelbank.pipeline import build_silver_from_frames

lake = Lakehouse(LAKEHOUSE_ROOT)
mappers = {"ibm_aml": map_ibm_aml, "paysim": map_paysim}
facts = [
    mappers[source](unbronze(lake.read(f"bronze_{source}"), SOURCE_COLUMNS[source]))
    for source in mappers
    if lake.exists(f"bronze_{source}")
]
fact, report = build_silver_from_frames(facts)
lake.write("silver_fact_transaction", fact)
lake.write("silver_dq_report", report)
print(f"silver_fact_transaction: {len(fact):,} rows; {int(fact['is_suspicious'].sum()):,} suspicious")

# METADATA ********************

# META {
# META   "language": "python",
# META   "language_group": "jupyter_python"
# META }
