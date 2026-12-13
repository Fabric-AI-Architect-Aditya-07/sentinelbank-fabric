"""
Deploy SentinelBank to a Fabric workspace (ADR-008).

Steps:
  1. Dry run: apply powerbi/parameter.yml for the environment to a copy of the
     items, fail on any <placeholder> left, and check the semantic model.
  2. Run sql/fabric-warehouse/*.sql on the Warehouse, batch by batch.
  3. Publish the semantic model with fabric-cicd.

Settings come only from environment variables (never the command line):
    SENTINELBANK_<ENV>_WORKSPACE_ID   workspace GUID
    SENTINELBANK_<ENV>_SQL_ENDPOINT   <name>.datawarehouse.fabric.microsoft.com
    SENTINELBANK_<ENV>_WAREHOUSE      Warehouse name
Sign-in uses DefaultAzureCredential: OpenID Connect in GitHub Actions,
`az login` locally. Steps 2 and 3 need: pip install -r requirements-deploy.txt

Usage (PowerShell):
    python scripts/deploy_fabric.py --environment DEV --dry-run
    python scripts/deploy_fabric.py --environment DEV
    python scripts/deploy_fabric.py --environment PROD --confirm-prod
"""

from __future__ import annotations

import argparse
import os
import struct
import sys
import tempfile
from pathlib import Path
from typing import Callable

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from sentinelbank.deploy import DeployError, Settings, read_settings, render_items, sql_batches  # noqa: E402
from sentinelbank.semantic_model import check_model  # noqa: E402

ITEMS = ROOT / "powerbi"
DDL = sorted((ROOT / "sql" / "fabric-warehouse").glob("*.sql"))
ITEM_TYPES = ["SemanticModel"]
SQL_SCOPE = "https://database.windows.net/.default"
SQL_COPT_SS_ACCESS_TOKEN = 1256   # pyodbc pre-connect attribute for an Entra ID token


def dry_run(environment: str, environ) -> Settings:
    settings = read_settings(environment, environ)
    with tempfile.TemporaryDirectory() as tmp:
        changed = render_items(ITEMS, Path(tmp), environment, environ)
        problems = check_model(Path(tmp) / "SentinelBank.SemanticModel", DDL)
    if problems:
        raise DeployError("Semantic model checks failed: " + "; ".join(problems))
    batches = sum(len(sql_batches(p.read_text(encoding="utf-8"))) for p in DDL)
    print(f"Dry run {settings.environment}: {len(changed)} file(s) parameterised, no placeholders left, "
          f"model checks passed, {batches} DDL batches in {len(DDL)} scripts")
    return settings


def connect_warehouse(settings: Settings, credential):
    import pyodbc

    token = credential.get_token(SQL_SCOPE).token.encode("utf-16-le")
    return pyodbc.connect(
        f"Driver={{ODBC Driver 18 for SQL Server}};Server={settings.sql_endpoint},1433;"
        f"Database={settings.warehouse};Encrypt=yes;TrustServerCertificate=no",
        attrs_before={SQL_COPT_SS_ACCESS_TOKEN: struct.pack(f"<I{len(token)}s", len(token), token)},
        autocommit=True,
    )


def apply_ddl(settings: Settings, connect: Callable[[], object]) -> int:
    """Run every DDL batch in file order; all scripts are safe to re-run."""
    conn = connect()
    count = 0
    try:
        cursor = conn.cursor()
        for path in DDL:
            for batch in sql_batches(path.read_text(encoding="utf-8")):
                cursor.execute(batch)
                count += 1
            print(f"  DDL {path.name}: done")
    finally:
        conn.close()
    return count


def publish_items(settings: Settings, credential, fabric_cicd=None) -> None:
    if fabric_cicd is None:
        import fabric_cicd
    fabric_cicd.append_feature_flag("enable_environment_variable_replacement")
    workspace = fabric_cicd.FabricWorkspace(
        workspace_id=settings.workspace_id,
        environment=settings.environment,
        repository_directory=str(ITEMS),
        item_type_in_scope=ITEM_TYPES,
        token_credential=credential,
    )
    fabric_cicd.publish_all_items(workspace)
    print(f"  Published {', '.join(ITEM_TYPES)} to the {settings.environment} workspace")


def main(argv: list[str] | None = None, environ=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--environment", required=True, type=str.upper, choices=["DEV", "PROD"])
    parser.add_argument("--dry-run", action="store_true", help="Check everything locally; deploy nothing")
    parser.add_argument("--confirm-prod", action="store_true", help="Required to deploy to PROD")
    parser.add_argument("--skip-ddl", action="store_true", help="Do not run the Warehouse DDL")
    args = parser.parse_args(argv)
    environ = os.environ if environ is None else environ

    try:
        settings = dry_run(args.environment, environ)
    except DeployError as e:
        print(f"Deployment check failed: {e}", file=sys.stderr)
        return 1
    if args.dry_run:
        return 0
    if settings.environment == "PROD" and not args.confirm_prod:
        print("Refusing to deploy to PROD without --confirm-prod", file=sys.stderr)
        return 2

    try:
        from azure.identity import DefaultAzureCredential
    except ImportError:
        print("Deployment needs: pip install -r requirements-deploy.txt", file=sys.stderr)
        return 1
    credential = DefaultAzureCredential()
    if not args.skip_ddl:
        apply_ddl(settings, lambda: connect_warehouse(settings, credential))
    publish_items(settings, credential)
    print(f"Deployed to {settings.environment}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
