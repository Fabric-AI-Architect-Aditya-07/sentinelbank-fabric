"""
Seed the Azure SQL core-banking tables (core.bank, core.entity, core.account)
from the IBM AML accounts file.

Authentication uses Microsoft Entra ID (interactive browser sign-in), so no
password is stored anywhere.

Usage (PowerShell):
    $env:SQL_SERVER   = "sbk-sql-xxxx.database.windows.net"
    $env:SQL_DATABASE = "sbk-corebanking"
    python scripts/seed_core_banking.py                     # loads the sample
    python scripts/seed_core_banking.py --file data/raw/HI-Small_accounts.csv
    python scripts/seed_core_banking.py --dry-run           # validate only, no DB
"""

from __future__ import annotations

import argparse
import os
import sys

import pandas as pd

DEFAULT_FILE = "data/sample/aml_accounts_sample.csv"
BATCH_SIZE = 5_000


def build_tables(path: str) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Split the flat accounts file into bank, entity and account tables."""
    df = pd.read_csv(path, dtype=str).rename(
        columns={
            "Bank Name": "bank_name",
            "Bank ID": "bank_id",
            "Account Number": "account_number",
            "Entity ID": "entity_id",
            "Entity Name": "entity_name",
        }
    )
    df = df.apply(lambda s: s.str.strip())
    df["bank_id"] = df["bank_id"].astype(int)

    # Bank: one row per bank_id. Country is derived from "<Country> Bank #<n>" names.
    bank = df[["bank_id", "bank_name"]].drop_duplicates("bank_id").copy()
    bank["bank_country"] = bank["bank_name"].str.extract(r"^(.*) Bank #\d+$")[0]
    bank["bank_country"] = bank["bank_country"].where(bank["bank_country"].notna(), None)

    # Entity: account holder. Type is the part of the name before " #<n>".
    entity = df[["entity_id", "entity_name"]].drop_duplicates("entity_id").copy()
    entity["entity_type"] = entity["entity_name"].str.split(" #").str[0]

    account = df[["bank_id", "account_number", "entity_id"]].drop_duplicates(
        ["bank_id", "account_number"]
    )

    return bank, entity, account


def validate(bank: pd.DataFrame, entity: pd.DataFrame, account: pd.DataFrame) -> None:
    """Fail fast on key problems before touching the database."""
    assert bank["bank_id"].is_unique, "Duplicate bank_id"
    assert entity["entity_id"].is_unique, "Duplicate entity_id"
    assert not account.duplicated(["bank_id", "account_number"]).any(), "Duplicate account key"
    assert account["bank_id"].isin(bank["bank_id"]).all(), "Account with unknown bank"
    assert account["entity_id"].isin(entity["entity_id"]).all(), "Account with unknown entity"


def insert(cursor, table: str, frame: pd.DataFrame) -> None:
    cols = list(frame.columns)
    sql = f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})"
    rows = [tuple(r) for r in frame.astype(object).where(frame.notna(), None).itertuples(index=False)]
    for i in range(0, len(rows), BATCH_SIZE):
        cursor.executemany(sql, rows[i : i + BATCH_SIZE])
    print(f"  {table}: {len(rows):,} rows")


def load(bank: pd.DataFrame, entity: pd.DataFrame, account: pd.DataFrame) -> None:
    import pyodbc  # imported here so --dry-run works without the driver

    server = os.environ.get("SQL_SERVER")
    database = os.environ.get("SQL_DATABASE")
    if not server or not database:
        sys.exit("Set SQL_SERVER and SQL_DATABASE environment variables first.")

    conn_str = (
        "Driver={ODBC Driver 18 for SQL Server};"
        f"Server=tcp:{server},1433;Database={database};"
        "Encrypt=yes;TrustServerCertificate=no;Connection Timeout=60;"
        "Authentication=ActiveDirectoryInteractive;"
    )
    # A paused serverless database can take up to a minute to wake up.
    with pyodbc.connect(conn_str, autocommit=False) as conn:
        cur = conn.cursor()
        cur.fast_executemany = True

        print("Clearing existing rows (full reload)...")
        for table in ("core.account", "core.entity", "core.bank"):
            cur.execute(f"DELETE FROM {table}")

        print("Inserting...")
        insert(cur, "core.bank", bank)
        insert(cur, "core.entity", entity)
        insert(cur, "core.account", account)

        conn.commit()
    print("Done.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--file", default=DEFAULT_FILE, help="Accounts CSV to load")
    parser.add_argument("--dry-run", action="store_true", help="Validate and print counts only")
    args = parser.parse_args()

    bank, entity, account = build_tables(args.file)
    validate(bank, entity, account)

    print(f"Source: {args.file}")
    print(f"  banks: {len(bank):,} | entities: {len(entity):,} | accounts: {len(account):,}")
    print(f"  entity types: {entity['entity_type'].value_counts().to_dict()}")

    if not args.dry_run:
        load(bank, entity, account)


if __name__ == "__main__":
    main()
