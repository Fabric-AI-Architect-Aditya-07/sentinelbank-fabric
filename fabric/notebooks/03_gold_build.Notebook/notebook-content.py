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

# # Gold: star schema, rule alerts and ML ranking
# 
# Builds the Gold star schema, runs the detection rules (ADR-003) and ranks their alerts with the model (ADR-005), then writes every `gold_*` table. `sql/fabric-warehouse/load/load_gold.sql` copies them into the Warehouse.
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
TRAIN_UNTIL = "2022-09-06"   # last day the ranking model trains on

# METADATA ********************

# META {
# META   "language": "python",
# META   "language_group": "jupyter_python"
# META }

# CELL ********************

from sentinelbank.canonical import conform
from sentinelbank.lakehouse import Lakehouse
from sentinelbank.pipeline import build_gold_tables

lake = Lakehouse(LAKEHOUSE_ROOT)
fact = conform(lake.read("silver_fact_transaction"))
tables = build_gold_tables(fact, TRAIN_UNTIL)
for name, frame in tables.items():
    lake.write(f"gold_{name}", frame)
    print(f"gold_{name}: {len(frame):,} rows")

# METADATA ********************

# META {
# META   "language": "python",
# META   "language_group": "jupyter_python"
# META }
