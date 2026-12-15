# Running the pipeline in Fabric

Design: [ADR-009](adr/ADR-009-lakehouse-notebooks.md). Notebooks: [`fabric/notebooks/`](../fabric/notebooks/). Warehouse load: [`load_gold.sql`](../sql/fabric-warehouse/load/load_gold.sql).

```
Files/raw/*.csv ──01──▶ bronze_* ──02──▶ silver_* ──03──▶ gold_* ──load_gold.sql──▶ Warehouse gold.* ──▶ semantic model
```

| Step | Writes | Stops when |
|---|---|---|
| `01_bronze_ingest` | `bronze_ibm_aml`, `bronze_paysim` (all text, plus file, row number and load time) | a file is missing |
| `02_silver_transform` | `silver_fact_transaction`, `silver_dq_report` | any of the 31 data quality checks fails |
| `03_gold_build` | 7 `gold_*` tables, including ranked alerts | Silver is missing |
| `load_gold.sql` | Warehouse `gold.*` tables, in one transaction | any insert fails (nothing changes) |

## Try it locally first

```powershell
python scripts/run_notebooks.py          # writes data/lakehouse/Tables/... as real Delta tables
```

CI runs the same notebooks on every push, and a test checks that their Silver equals the batch build and their Gold has the same 1,440 alerts.

## In a Fabric workspace

1. **Lakehouse.** Create a Lakehouse named `SentinelBank_Lakehouse` in the same workspace as the Warehouse (`load_gold.sql` uses this name).
2. **Package.** Build the wheel and upload it to the Lakehouse folder `Files/packages/`:
   ```powershell
   pip wheel . --no-deps -w dist      # dist/sentinelbank-0.1.0-py3-none-any.whl
   ```
3. **Source files.** Upload the raw CSVs to `Files/raw/` (for example `HI-Small_Trans.csv`; see [`data/README.md`](../data/README.md)).
4. **Notebooks.** They arrive with Git integration (ADR-008). Open each one, attach `SentinelBank_Lakehouse` as the default Lakehouse, and check the parameters cell (`IBM_FILE`, `PAYSIM_FILE`, `TRAIN_UNTIL`).
5. **Run** `01_bronze_ingest`, `02_silver_transform`, `03_gold_build` in order.
6. **Load the Warehouse.** Run `sql/fabric-warehouse/load/load_gold.sql` in the Warehouse SQL editor.
7. **Schedule.** Put steps 5 and 6 in a Data Factory pipeline (three Notebook activities, then a Script activity) and schedule it daily.

## Known gaps

- Not yet run in Fabric: the wheel install, the `/lakehouse/default` mount and the cross-database insert need a workspace to confirm.
- `deploy_fabric.py` publishes only the semantic model so far; notebooks reach Dev through Git integration. Adding them to Prod deployment is a later step.
- Each run reloads everything. That suits daily batches of the sample and HI-Small (5M rows); larger data would need incremental loads or Spark.
