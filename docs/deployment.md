# Deployment: Dev → Prod

Design: [ADR-008](adr/ADR-008-deployment.md). Script: [`scripts/deploy_fabric.py`](../scripts/deploy_fabric.py). Workflow: [`.github/workflows/deploy.yml`](../.github/workflows/deploy.yml).

| | Dev | Prod |
|---|---|---|
| How it changes | Fabric Git integration on `main` (folder `powerbi/`) | **Deploy to Fabric** workflow, started by hand |
| Approval | Pull request review | Pull request review **and** a reviewer on the GitHub `PROD` environment |
| Connection values | `powerbi/parameter.yml` → `DEV` | `powerbi/parameter.yml` → `PROD` |

## What CI checks on every push

`deploy_fabric.py --dry-run` runs for both environments with made-up values. It fails if:

- a setting is missing or the wrong shape (workspace GUID, `*.datawarehouse.fabric.microsoft.com` endpoint, Warehouse name);
- `parameter.yml` has no value for an environment, or a `find_value` no longer matches a file;
- any `<placeholder>` is left in the model after the values are applied;
- the semantic model no longer matches the Warehouse DDL (ADR-006).

## One-time setup

1. **Workspaces.** Create `SentinelBank-Dev` and `SentinelBank-Prod`, each with a Warehouse (for example `SentinelBank_DEV` and `SentinelBank`).
2. **Dev Git integration.** In the Dev workspace: Workspace settings → Git integration → GitHub, this repository, branch `main`, folder `powerbi`.
3. **App registration for deployment.** In Microsoft Entra ID:
   - Register an app. Under Certificates & secrets → Federated credentials, add one per GitHub environment: *GitHub Actions deploying Azure resources*, entity type **Environment**, names `DEV` and `PROD`. No client secret is needed.
   - In the Fabric admin portal, allow service principals to use Fabric APIs, for a security group that contains the app.
   - Add the app as **Contributor** (or Admin) on both workspaces.
4. **GitHub environments.** Settings → Environments → create `DEV` and `PROD`. On `PROD`, add yourself as a required reviewer. Add these **variables** (not secrets) to each:

   | Variable | Example |
   |---|---|
   | `AZURE_CLIENT_ID` | Application (client) ID of the app registration |
   | `AZURE_TENANT_ID` | Directory (tenant) ID |
   | `SENTINELBANK_<ENV>_WORKSPACE_ID` | Workspace ID from the workspace URL |
   | `SENTINELBANK_<ENV>_SQL_ENDPOINT` | Warehouse settings → SQL connection string |
   | `SENTINELBANK_<ENV>_WAREHOUSE` | Warehouse name |

   `<ENV>` is `DEV` in the `DEV` environment and `PROD` in the `PROD` one.

## Deploy

GitHub → Actions → **Deploy to Fabric** → Run workflow → choose `DEV` or `PROD`. For `PROD` the run waits for approval. The job runs the dry run, signs in with OpenID Connect, runs the Warehouse DDL, then publishes the semantic model.

From your own machine (Python 3.9–3.14, ODBC Driver 18, signed in with `az login`):

```powershell
pip install -r requirements-deploy.txt
$env:SENTINELBANK_DEV_WORKSPACE_ID = "<workspace-id>"
$env:SENTINELBANK_DEV_SQL_ENDPOINT = "<endpoint>.datawarehouse.fabric.microsoft.com"
$env:SENTINELBANK_DEV_WAREHOUSE    = "SentinelBank_DEV"
python scripts/deploy_fabric.py --environment DEV --dry-run
python scripts/deploy_fabric.py --environment DEV
```

## After the first deploy

- Load Gold data into the Warehouse: run the notebooks and `load_gold.sql` ([guide](fabric-pipeline.md)).
- Add investigators to `gold.security_user_bank` and to the semantic model roles (ADR-006), and give them Viewer access or the app only.
- Set the semantic model to use a fixed identity for its Warehouse connection.
