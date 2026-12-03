# ADR-001: Microsoft Fabric as the unified platform, with Azure SQL as the operational source

- **Status:** Accepted
- **Date:** 2026-12-03
- **Deciders:** Aditya Ahire

## Context

SentinelBank must combine three kinds of workload on one platform:

1. **Batch** — historical core-banking and mobile-wallet transactions (millions of rows).
2. **Real time** — transactions scored by detection rules within seconds.
3. **BI and AI** — investigator dashboards, an ML risk model and an AI copilot.

Constraints:

- Budget is limited to free tiers (Fabric trial, Azure SQL free offer, Claude Pro).
- One person builds and operates it, so the number of separate services must stay small.
- Governance (security, lineage, CI/CD) has to be demonstrable, not bolted on later.

## Options considered

| Option | Pros | Cons |
|---|---|---|
| **A. Microsoft Fabric (Lakehouse + Warehouse + Eventhouse) + Azure SQL source** | One storage layer (OneLake), batch + real-time + BI in one SaaS, Direct Lake for Power BI, built-in Git and deployment pipelines | Some AI features (Data Agent, Copilot, AI functions) not available on trial capacity |
| B. Azure Databricks + ADLS + Power BI | Mature ML tooling, Unity Catalog | More services to wire together, extra cost, Power BI needs Import or DirectQuery |
| C. Azure Synapse + Stream Analytics + Power BI | Familiar Azure services | Synapse is in maintenance mode; more moving parts; higher cost |

## Decision

Use **Option A**.

- **Azure SQL Database (free offer)** plays the bank's operational core-banking system. Its tables have primary keys so they can be mirrored.
- **Fabric Mirroring** replicates Azure SQL into OneLake with no pipelines to maintain.
- **Lakehouse** holds Bronze and Silver (Delta, PySpark) — best fit for semi-structured and large files.
- **Warehouse** holds the Gold star schema — T-SQL for analysts and a clear serving contract.
- **Eventhouse (KQL)** handles real-time rules on streamed transactions.
- **Power BI Direct Lake** reads Gold without import refreshes.
- Trial-only AI gaps are covered by a **custom MCP server + Claude**, which also keeps the AI layer vendor-neutral.

## Consequences

**Positive**
- Single copy of data in OneLake shared by every engine.
- Batch, streaming, ML and BI demonstrated in one workspace with one security model.
- Git integration and deployment pipelines give Dev → Prod promotion out of the box.

**Negative / risks**
- **Trial capacity ends after 60 days.** Mitigation: everything is defined in Git (notebooks, SQL, KQL, PBIP) and can be redeployed to any F-SKU.
- **Azure SQL free offer has a monthly compute limit.** Mirroring and seeding consume it. Mitigation: database set to *auto-pause until next month* when the free limit is used up, so it is never billed; load the sample first, full data only when needed.
- **Data Agent and Copilot unavailable on trial.** Mitigation: MCP-based copilot; document how Fabric Data Agent would replace it on a paid SKU.
