# SentinelBank — AML & Fraud Triage Platform on Microsoft Fabric

> An end-to-end, governed financial-crime analytics platform built on Microsoft Fabric: real-time transaction monitoring, ML-based alert prioritisation and an AI investigator copilot.

![status](https://img.shields.io/badge/status-MVP%20in%20progress-orange) ![platform](https://img.shields.io/badge/platform-Microsoft%20Fabric-0078D4) [![CI](https://github.com/Fabric-AI-Architect-Aditya-07/sentinelbank-fabric/actions/workflows/ci.yml/badge.svg)](https://github.com/Fabric-AI-Architect-Aditya-07/sentinelbank-fabric/actions/workflows/ci.yml)

---

## 1. Problem

Rule-based Anti-Money-Laundering (AML) systems are known for very high false-positive rates. Investigators spend hours clearing harmless alerts while real laundering patterns slip through. At the same time, a bank that acquires a mobile-wallet business ends up with **two transaction systems, two schemas and no single view of risk**.

**SentinelBank** addresses this by:

- Unifying core-banking and mobile-wallet transactions into one **canonical transaction model**
- Detecting suspicious activity in **near real time** with KQL rules
- **Re-ranking alerts with ML** so investigators work the riskiest cases first
- Giving investigators an **AI copilot** (Claude + a custom MCP server) that summarises cases on demand
- Doing all of this with **governance built in**: PII masking, row/object-level security, Git-based CI/CD

## 2. Architecture

```mermaid
flowchart LR
    subgraph Sources
        A[Azure SQL<br/>core banking] -->|Mirroring| L
        B[IBM AML transactions] -->|Replay → Eventstream| E
        C[PaySim mobile wallet] -->|Pipeline| L
        D[ECB FX rates] -->|Pipeline| L
    end

    subgraph Fabric[Microsoft Fabric — OneLake]
        E[Eventhouse<br/>KQL real-time rules]
        L[Lakehouse<br/>Bronze → Silver]
        W[Warehouse<br/>Gold star schema]
        M[Notebook + MLflow<br/>alert risk model]
        L --> W
        E --> W
        W --> M --> W
    end

    subgraph Serving
        P[Power BI<br/>Direct Lake]
        X[MCP server] --> Cl[Claude Desktop<br/>Investigator Copilot]
    end

    W --> P
    W --> X
```

## 3. Tech stack

| Layer | Tools |
|---|---|
| Sources | Azure SQL Database (free offer), ADLS Gen2, public APIs |
| Ingestion | Fabric Mirroring, Data Factory pipelines, Eventstream |
| Storage & compute | OneLake, Lakehouse (Delta), Warehouse, Eventhouse (KQL) |
| Engineering | PySpark, T-SQL, KQL, Python |
| ML / AI | MLflow, LightGBM, Claude, Model Context Protocol (MCP) |
| BI | Power BI (Direct Lake, PBIP/TMDL, RLS/OLS) |
| Governance & DevOps | Workspace roles, OneLake security, Purview hub, Git integration, deployment pipelines, GitHub Actions |

## 4. Data

All data is public or synthetic. Raw files are **not** stored in this repo — see [`data/README.md`](data/README.md).

| Dataset | Use |
|---|---|
| IBM Transactions for AML (HI-Small) | Core-banking transactions with laundering labels |
| PaySim | Mobile-wallet transactions with fraud labels |
| ECB FX reference rates | Currency normalisation |

## 5. Repository structure

```
├─ .github/workflows/ CI: pipeline + tests on pandas 2.2 and latest, semantic model validation; manual Fabric deploy
├─ data/            sample data + data source documentation
├─ docs/adr/        Architecture Decision Records
├─ docs/data-dictionary/ column-level table definitions
├─ docs/architecture/ diagrams
├─ docs/setup-*.md  step-by-step environment setup guides
├─ sql/azure-sql/   core-banking source schema
├─ sql/fabric-warehouse/ Gold star schema and alert tables (T-SQL); load/ copies Gold from the Lakehouse
├─ fabric/notebooks/ Bronze/Silver/Gold notebooks (Fabric Python, Delta)
├─ fabric/kql/      real-time detection rules
├─ scripts/         data sampling, seeding and replay scripts
├─ src/sentinelbank/ shared Python: canonical mappings, data quality, Gold, FX, rules, streaming, ML re-ranking, model checks, copilot MCP server, deployment, Lakehouse (installable wheel)
├─ tests/           data, mapping and model tests (no database needed)
├─ tools/validate-tmdl/ loads the Power BI model with Microsoft's TMDL parser (.NET)
└─ powerbi/         semantic model and reports (PBIP)
```

## 6. Getting started

```powershell
git clone https://github.com/Fabric-AI-Architect-Aditya-07/sentinelbank-fabric.git
cd sentinelbank-fabric
py -m venv .venv; .\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python -m unittest discover -s tests -v          # sample data + mapping tests
python scripts/seed_core_banking.py --dry-run    # validate the core-banking load
python scripts/build_silver.py                   # sample → Silver fact_transaction + data quality report
python scripts/build_gold.py                     # sample → Gold star schema (dims, transactions, ranked alerts)
python scripts/run_rules.py                      # sample → alerts + rules-only baseline metrics
python scripts/replay_transactions.py            # sample → real-time event stream (JSON Lines)
python scripts/detect_stream.py --check-against data/alerts/alerts.csv.gz   # streaming rules = batch rules
python scripts/rerank_alerts.py --check          # ML-ranked alert queue vs rules-only queues
python scripts/check_semantic_model.py           # Power BI model = Warehouse DDL, security roles hold
python scripts/copilot_smoke_test.py             # copilot MCP server over stdio: open the top case
python scripts/run_notebooks.py                  # Fabric notebooks locally: Bronze → Silver → Gold as Delta tables
```

Deploying to Fabric (Dev → Prod) is described in [`docs/deployment.md`](docs/deployment.md):

```powershell
python scripts/deploy_fabric.py --environment DEV --dry-run   # needs SENTINELBANK_DEV_* settings
```

To stand up the Azure SQL source, follow [`docs/setup-azure-sql.md`](docs/setup-azure-sql.md). To connect the copilot to Claude Desktop, see [`docs/copilot.md`](docs/copilot.md). To run the pipeline in Fabric, see [`docs/fabric-pipeline.md`](docs/fabric-pipeline.md).

## 7. Roadmap

**Phase 1 — MVP**
- [x] Repo scaffold, data samples, data documentation
- [x] Sample data tests in CI (GitHub Actions)
- [x] Canonical transaction model: design (ADR-002), data dictionary, source mappings and unit tests
- [x] Local Silver + Gold build with data quality checks, run in CI on pandas 2.2 and latest
- [x] Rules-only detection baseline: 4 typology rules ([catalogue](docs/detection-rules.md)), KQL functions, scored in CI
- [x] Real-time replay ([ADR-004](docs/adr/ADR-004-real-time-replay.md)): JSON events, paced replay to file or Eventstream, streaming detection that matches batch alerts in CI
- [ ] Azure SQL core-banking source + Fabric Mirroring *(in progress: schema, seed script and [setup guide](docs/setup-azure-sql.md) ready)*
- [ ] Bronze → Silver → Gold medallion, canonical transaction model *(in progress: [Fabric notebooks](fabric/notebooks/) write Bronze, Silver and Gold as Delta and [load the Warehouse](sql/fabric-warehouse/load/load_gold.sql) ([ADR-009](docs/adr/ADR-009-lakehouse-notebooks.md)); they run in CI against local Delta tables; next: run them in Fabric — see [the guide](docs/fabric-pipeline.md))*
- [ ] Real-time ingestion and KQL detection rules *(in progress: [rule functions](fabric/kql/), baseline and [replay script](scripts/replay_transactions.py) ready and checked locally; next: connect Eventstream → Eventhouse in Fabric)*
- [x] ML alert re-ranking ([ADR-005](docs/adr/ADR-005-ml-alert-reranking.md)): explainable model that re-orders rule alerts; on held-out days it doubles average precision over the amount-sorted queue ([results](docs/detection-rules.md#ml-re-ranking)), checked in CI
- [ ] Direct Lake semantic model with RLS + triage report *(in progress: [model](powerbi/SentinelBank.SemanticModel) with measures and 3 security roles ([ADR-006](docs/adr/ADR-006-semantic-model.md)), checked in CI; next: triage report, then test in Fabric)*
- [x] MCP server + Claude investigator copilot ([ADR-007](docs/adr/ADR-007-investigator-copilot.md), [guide](docs/copilot.md)): four read-only case tools with the model's own score reasons, scoped like the security roles, tested over stdio in CI *(next: read Gold from the Warehouse)*
- [ ] Dev → Prod deployment pipeline with Git integration *(in progress: [ADR-008](docs/adr/ADR-008-deployment.md), [deploy script](scripts/deploy_fabric.py) and manual [workflow](.github/workflows/deploy.yml), dry run for both environments in CI; next: set up the workspaces and run it — see [the guide](docs/deployment.md))*

**Phase 2**
- [ ] CFPB complaints intelligence (NLP)
- [ ] Infrastructure as Code (Bicep) + PBIP pull-request validation in CI
- [ ] Activator alerts, Purview labelling and lineage write-up

## 8. Architecture decisions

See [`docs/adr/`](docs/adr/).

## 9. Author

**Aditya Ahire** — BI / Fabric Architect
Certifications: PL-300 · DP-600 · DP-700
