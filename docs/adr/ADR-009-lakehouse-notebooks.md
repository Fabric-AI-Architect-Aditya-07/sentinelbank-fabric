# ADR-009: Medallion notebooks on the Lakehouse, Gold loaded into the Warehouse

- **Status:** Accepted
- **Date:** 2026-12-15
- **Deciders:** Aditya Ahire

## Context

Silver and Gold are built by the `sentinelbank` package and checked in CI, but only as CSV files on a laptop. In Fabric the same steps must run as scheduled notebooks that write Delta tables to the Lakehouse, and the Gold tables must reach the Warehouse that the semantic model reads (ADR-006). Two things matter most:

- **One implementation.** The notebooks must not copy the mapping, quality, rules or ranking code, or the two will drift apart.
- **Tested without Fabric**, like everything else.

## Options considered

| Option | Pros | Cons |
|---|---|---|
| **A. Fabric Python notebooks (pandas) that install the `sentinelbank` wheel and write Delta with `deltalake`** | Same code as CI; notebooks are thin; run locally in tests against real Delta tables | Single machine: fine for the sample and HI-Small (5M rows), not for much more |
| B. PySpark notebooks with the logic rewritten in Spark | Scales out | Second implementation of every rule and check; needs Spark and Java to test |
| C. Dataflows Gen2 | Low code | Logic in the UI, not in Git; nothing to unit-test |

## Decision

Use **Option A**. Notebooks live in [`fabric/notebooks/`](../../fabric/notebooks/) in Fabric's Git format (`<name>.Notebook/notebook-content.py`).

1. **Layers as Delta tables** in the default Lakehouse, named by layer: `bronze_*`, `silver_*`, `gold_*`.
2. **Bronze** keeps every source column as text, plus `_source_file`, `_row_number` and `_ingested_at`. Re-loading a file replaces only that file's rows, so a run can be repeated safely.
3. **Silver** maps Bronze to the canonical model and runs the 31 data quality checks; a failed check stops the run and writes nothing.
4. **Gold** builds the star schema, runs the rules and the ranking model, and writes the alert tables.
5. **Timestamps** are written as UTC (`timestamp` in Delta) and read back as naive UTC, so no table needs the newer `timestamp_ntz` feature.
6. **The package reaches Fabric as a wheel** (`pyproject.toml`), uploaded to the Lakehouse `Files/packages/` folder and installed by the first cell of each notebook.
7. **Warehouse load** is [`load/load_gold.sql`](../../sql/fabric-warehouse/load/load_gold.sql): delete and re-insert each Gold table from the Lakehouse SQL endpoint in one transaction.
8. **Tested locally.** A test runs each notebook's cells in order with the Lakehouse path pointed at a temporary folder, then compares the Delta tables with the batch build.

## Consequences

**Positive**
- A change to a rule or check reaches CI, the local scripts and the Fabric notebooks at once.
- The notebooks are run in CI, not just stored.

**Negative / risks**
- **Not yet run in Fabric.** Mounting, the wheel install and the cross-database insert need a workspace to confirm.
- **Full reload each run.** Fine for daily batches of this size; incremental loads come later if needed.
- **Single-node pandas.** Moving to Spark later would reuse the tests as the specification.
