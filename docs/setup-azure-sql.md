# Setup: Azure SQL core-banking source

This guide stands up the operational source that Fabric Mirroring replicates into OneLake (see [ADR-001](adr/ADR-001-platform-choice.md)). It covers roadmap item 2: **Azure SQL core-banking source**.

| Step | What | Time |
|---|---|---|
| 1 | Local Python environment + dry run | 10 min |
| 2 | Azure SQL Database (free offer) | 20 min |
| 3 | Create the `core` schema | 5 min |
| 4 | Seed bank, entity and account tables | 10 min |
| 5 | Verify | 5 min |

> No server names, user names or secrets are stored in this repo. Use your own names below and keep them in local environment variables.

---

## 1. Local Python environment

Requirements: Python 3.12 or newer (tested on 3.15) and the files in [`requirements.txt`](../requirements.txt).

```powershell
cd C:\sentinelbank-fabric
py -m venv .venv                      # .venv/ is git-ignored
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python scripts/seed_core_banking.py --dry-run
```

A dry run builds and validates the three tables without connecting to a database. Expected output for the committed sample:

```
Source: data/sample/aml_accounts_sample.csv
  banks: 3,781 | entities: 7,733 | accounts: 10,000
```

For the full file (`--file data/raw/HI-Small_accounts.csv`): **30,470 banks, 166,207 entities, 518,581 accounts**. All values fit the column sizes in `01_schema.sql`.

## 2. Create the Azure SQL Database (free offer)

In the Azure portal: **Create a resource → SQL Database**, then select **Apply offer** on the free-offer banner.

| Setting | Value | Why |
|---|---|---|
| Resource group | `rg-sentinelbank` | Keep all project resources together |
| Database name | `sbk-corebanking` | Matches the seed script examples |
| Server | new, e.g. `sbk-sql-<suffix>` | Name must be globally unique |
| Authentication | **Microsoft Entra-only**, yourself as admin | No SQL passwords; the seed script signs in through Entra |
| Free limit behaviour | **Auto-pause the database until next month** | Never billed (ADR-001 risk mitigation) |
| Backup redundancy | Locally redundant | Cheapest; this is demo data |

**Networking** (on the server):
- Connectivity: public endpoint.
- Firewall: **Add current client IP address** so the seed script can connect.
- **Allow Azure services and resources to access this server**: Yes. Fabric Mirroring needs it.

**Identity** (on the server, needed later for Mirroring):
- Server → **Identity** → System assigned managed identity: **On**.

## 3. Create the schema

Run [`sql/azure-sql/01_schema.sql`](../sql/azure-sql/01_schema.sql) in either:
- the portal's **Query editor** (database → Query editor, sign in with Entra), or
- VS Code with the **SQL Server (mssql)** extension.

The script is idempotent: re-running it does not drop or duplicate anything. The final `SELECT` should list `account`, `bank` and `entity` in schema `core`.

## 4. Seed the tables

Install **Microsoft ODBC Driver 18 for SQL Server** once, then:

```powershell
.\.venv\Scripts\Activate.ps1
$env:SQL_SERVER   = "<your-server>.database.windows.net"
$env:SQL_DATABASE = "sbk-corebanking"
python scripts/seed_core_banking.py                 # sample: 10,000 accounts
```

A browser window opens for Entra sign-in. The script deletes existing rows and reloads all three tables in one transaction, so a failed run leaves the old data in place.

Load the full file only when it's needed, because it uses more of the monthly free compute:

```powershell
python scripts/seed_core_banking.py --file data/raw/HI-Small_accounts.csv
```

## 5. Verify

```sql
SELECT 'bank' AS tbl, COUNT(*) AS rows FROM core.bank
UNION ALL SELECT 'entity',  COUNT(*) FROM core.entity
UNION ALL SELECT 'account', COUNT(*) FROM core.account;
```

The counts must match the dry run (3,781 / 7,733 / 10,000 for the sample).

## Troubleshooting

| Symptom | Fix |
|---|---|
| First connection times out | A paused serverless database takes up to a minute to resume. Run the script again. |
| `Cannot open server ... client IP` | Your IP changed. Add it again under server → Networking → Firewall rules. |
| `Data source name not found` | ODBC Driver 18 isn't installed, or Python and the driver are different bitness (both must be 64-bit). |
| `Login failed for user '<token-identified principal>'` | Your Entra account isn't the server admin, or you signed in with a different account. |

## Next: Fabric Mirroring

Once the tables are loaded: Fabric workspace → **New item → Mirrored Azure SQL Database**, connect with your Entra account and select all tables in `core`. Mirroring continuously reads the database and uses part of the monthly free compute, so watch the free-offer usage meter in the portal.
