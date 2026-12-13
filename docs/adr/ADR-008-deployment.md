# ADR-008: Dev → Prod deployment with Git integration and fabric-cicd

- **Status:** Accepted
- **Date:** 2026-12-13
- **Deciders:** Aditya Ahire

## Context

The repository now holds everything Fabric needs to run SentinelBank: Warehouse DDL, KQL functions, and the Power BI semantic model as TMDL (ADR-006). These must reach a Dev workspace for building and a Prod workspace that investigators use, with:

- the same files in both, differing only in connection values (Warehouse endpoint and name);
- no secrets or environment values in the repository;
- a person approving every Prod release;
- as much as possible checked in CI before anything is deployed, since there is no Fabric in CI.

## Options considered

| Option | Pros | Cons |
|---|---|---|
| **A. Dev synced to `main` by Fabric Git integration; Prod published by [fabric-cicd](https://microsoft.github.io/fabric-cicd/) from a manually started GitHub Actions workflow** | Code-first; Prod gets exactly the reviewed commit; values per environment in one `parameter.yml`; GitHub environments give the approval step | Two mechanisms to understand |
| B. Fabric deployment pipelines (Dev → Prod stages in the Fabric UI) | Built in, no code | Promotion is a manual click outside Git; rules per stage live in Fabric, not in review |
| C. Git integration for both workspaces (Prod synced to a `release` branch) | One mechanism | Prod changes on merge with no approval; no place to apply DDL or values per environment |

## Decision

Use **Option A**.

1. **Dev.** The Dev workspace is connected to `main` with Fabric Git integration (folder `powerbi/`). Developers change items in Dev and commit back, or change files in Git and update Dev.
2. **Prod.** `.github/workflows/deploy.yml`, started by hand with an environment (`DEV` or `PROD`), runs [`scripts/deploy_fabric.py`](../../scripts/deploy_fabric.py):
   1. **Dry run first.** Apply `parameter.yml` to a copy of the model, check that no `<placeholder>` is left, and run the semantic model checks (ADR-006) on the result.
   2. **Warehouse DDL.** Run `sql/fabric-warehouse/*.sql` in order, batch by batch. Every script is safe to re-run.
   3. **Items.** Publish the semantic model with fabric-cicd.
3. **Values per environment** live in [`powerbi/parameter.yml`](../../powerbi/parameter.yml) as `$ENV:` references. The values themselves are GitHub environment variables, never files in the repository.
4. **Sign-in without stored secrets.** The workflow signs in to Azure with OpenID Connect (a federated credential on an app registration), so no client secret is stored. Locally the script uses whatever `az login` or Visual Studio Code is signed in as.
5. **Approval.** The GitHub `PROD` environment requires a reviewer. The script itself also refuses `PROD` without `--confirm-prod`.
6. **Orphans are left alone.** Items in a workspace that are not in Git are not deleted automatically; removing them is a deliberate step.

## Consequences

**Positive**
- Prod only ever receives a commit that passed CI and a reviewer.
- A missing value for an environment fails the dry run, in CI, before deployment.
- Adding an item type later (notebooks, Eventhouse) is a change to `item_type_in_scope` and `parameter.yml`.

**Negative / risks**
- **Not yet run against Fabric.** The dry run is tested in CI; the DDL and publish steps need a real workspace, an app registration and the GitHub environment variables.
- **Two deploy paths for Dev.** Git integration and the workflow can both change Dev; use the workflow for Prod only, or for Dev when testing the workflow itself.
- **Data is not deployed.** The pipeline creates tables and the model; loading Gold data is the job of the Fabric notebooks.
- **fabric-cicd needs Python below 3.15**, so the deploy job pins Python 3.12.
