"""
Data quality checks for silver.fact_transaction.

Each check encodes one rule from docs/data-dictionary/fact_transaction.md and
counts the rows that break it. A load is accepted only when every check passes.

    from sentinelbank.quality import check_fact_transaction, assert_quality

    report = check_fact_transaction(fact)   # one row per check
    assert_quality(fact)                    # raises if any check fails
"""

from __future__ import annotations

from typing import Callable

import pandas as pd

from sentinelbank.canonical import (
    CANONICAL_COLUMNS,
    CANONICAL_SCHEMA,
    IBM_CURRENCY_CODES,
    IBM_SOURCE,
    IBM_TXN_TYPES,
    PAYSIM_SOURCE,
    PAYSIM_TXN_TYPES,
)

ID_PATTERN = r"(IBM|PS)-[0-9a-f]{20}"

# Columns that are never null, whatever the source (data dictionary "Null?" = No).
NOT_NULL = [
    "transaction_id", "source_system", "source_row_number", "channel", "event_ts",
    "event_date", "txn_type", "source_txn_type", "payer_party_key", "payer_account_id",
    "payee_party_key", "payee_account_id", "payee_party_type", "amount_sent",
    "currency_sent", "amount_received", "currency_received", "is_suspicious",
]
BALANCES = ["payer_balance_before", "payer_balance_after", "payee_balance_before", "payee_balance_after"]
TXN_TYPES = set(IBM_TXN_TYPES.values()) | set(PAYSIM_TXN_TYPES.values())


class DataQualityError(ValueError):
    """Raised when fact_transaction breaks one or more data quality rules."""


def _rules(df: pd.DataFrame) -> dict[str, pd.Series]:
    """Rule name -> boolean Series, True where the row BREAKS the rule."""
    ibm = df["source_system"] == IBM_SOURCE
    paysim = df["source_system"] == PAYSIM_SOURCE
    merchant = df["payee_party_type"] == "MERCHANT"
    currencies = set(IBM_CURRENCY_CODES.values())

    rules: dict[str, pd.Series] = {
        "transaction_id is unique": df["transaction_id"].duplicated(keep=False),
        "transaction_id format": ~df["transaction_id"].fillna("").str.fullmatch(ID_PATTERN),
        "source_system is known": ~(ibm | paysim),
        "txn_type is known": ~df["txn_type"].isin(TXN_TYPES),
        "currency is a 3-letter code": ~(
            df["currency_sent"].fillna("").str.fullmatch("[A-Z]{3}")
            & df["currency_received"].fillna("").str.fullmatch("[A-Z]{3}")
        ),
        "IBM currency is mapped": ibm & ~(
            df["currency_sent"].isin(currencies) & df["currency_received"].isin(currencies)
        ),
        "amounts are not negative": (df["amount_sent"] < 0) | (df["amount_received"] < 0),
        "event_date matches event_ts": df["event_date"] != df["event_ts"].dt.normalize(),
        "IBM rows have bank IDs": ibm & (df["payer_bank_id"].isna() | df["payee_bank_id"].isna()),
        "PaySim rows have no bank IDs": paysim & (df["payer_bank_id"].notna() | df["payee_bank_id"].notna()),
        "IBM rows have no balances": ibm & df[BALANCES].notna().any(axis=1),
        "merchant payee balances are null": merchant & df[["payee_balance_before", "payee_balance_after"]].notna().any(axis=1),
        "source flag only on PaySim": (ibm & df["is_flagged_by_source"].notna())
        | (paysim & df["is_flagged_by_source"].isna()),
    }
    for col in NOT_NULL:
        rules[f"{col} is not null"] = df[col].isna()
    return {name: broken.fillna(True).astype(bool) for name, broken in rules.items()}


def check_fact_transaction(df: pd.DataFrame) -> pd.DataFrame:
    """
    Run every check. Returns one row per check: check, failed_rows, example_ids, passed.

    A schema problem (missing columns or wrong dtypes) is reported as a single
    failed check, because the row-level rules cannot run without the schema.
    """
    schema_problems = [c for c in CANONICAL_COLUMNS if c not in df]
    if not schema_problems:
        schema_problems = [
            c for c, dtype in CANONICAL_SCHEMA.items() if df[c].dtype != pd.Series(dtype=dtype).dtype
        ]
    if schema_problems or list(df.columns) != CANONICAL_COLUMNS:
        return pd.DataFrame([{
            "check": "schema matches canonical model",
            "failed_rows": len(df),
            "example_ids": schema_problems or ["column order"],
            "passed": False,
        }])

    rows = []
    for name, broken in _rules(df).items():
        rows.append({
            "check": name,
            "failed_rows": int(broken.sum()),
            "example_ids": df.loc[broken, "transaction_id"].head(3).tolist(),
            "passed": not broken.any(),
        })
    return pd.DataFrame(rows)


def assert_quality(df: pd.DataFrame, report: Callable[[str], None] | None = None) -> pd.DataFrame:
    """Run the checks and raise DataQualityError if any fails. Returns the report."""
    result = check_fact_transaction(df)
    failed = result[~result["passed"]]
    if report:
        report(f"Data quality: {len(result) - len(failed)}/{len(result)} checks passed")
    if not failed.empty:
        lines = [f"  - {r.check}: {r.failed_rows:,} rows, e.g. {r.example_ids}" for r in failed.itertuples()]
        raise DataQualityError("fact_transaction failed data quality checks:\n" + "\n".join(lines))
    return result
