"""
Build the Gold star schema from silver.fact_transaction.

Tables (T-SQL definitions in sql/fabric-warehouse/01_gold_schema.sql):
    gold.dim_date         one row per calendar day in the data
    gold.dim_currency     one row per currency code
    gold.dim_party        one row per account or wallet, from either side of a transaction
    gold.fact_transaction slim fact keyed to the dimensions

Alert tables (ADR-006, sql/fabric-warehouse/02_alert_schema.sql):
    gold.dim_rule               one row per detection rule
    gold.fact_alert             one row per alert, with its ML score and rank
    gold.fact_alert_transaction one row per alert and linked transaction

This is the pandas reference implementation; the Warehouse loads the same
shapes with T-SQL.
"""

from __future__ import annotations

import pandas as pd

from sentinelbank.canonical import CANONICAL_SCHEMA, IBM_CURRENCY_CODES
from sentinelbank.fx import to_usd
from sentinelbank.rules import RULE_IDS

CURRENCY_NAMES = {code: name for name, code in IBM_CURRENCY_CODES.items()}
CRYPTO_CODES = {"XBT"}
NON_ISO_CODES = {"XBT"}  # Bitcoin has no ISO 4217 code

GOLD_FACT_COLUMNS = [
    "transaction_id", "date_key", "event_ts", "source_system", "channel", "txn_type",
    "payer_party_key", "payee_party_key", "amount_sent", "currency_sent",
    "amount_received", "currency_received", "is_cross_currency", "is_self_transfer",
    "is_suspicious",
]

RULES = {   # rule_id -> (name, typology), as in docs/detection-rules.md
    "STRUCTURING": ("Structuring", "Splitting cash to stay under a reporting threshold"),
    "FAN_OUT": ("Fan-out", "Spreading funds across many accounts"),
    "FAN_IN": ("Fan-in", "Collecting funds from many accounts"),
    "PASS_THROUGH": ("Pass-through", "Money mule / rapid in-out"),
}
GOLD_ALERT_COLUMNS = [
    "alert_id", "date_key", "rule_id", "party_key", "txn_count", "total_amount_usd",
    "ml_score", "ml_rank_in_day", "ml_top_transaction_id", "is_holdout", "is_suspicious",
]
GOLD_ALERT_TXN_COLUMNS = [
    "alert_id", "transaction_id", "event_ts", "txn_type", "direction",
    "counterparty_key", "amount_usd", "is_top_transaction",
]


def date_key(ts: pd.Series) -> pd.Series:
    """YYYYMMDD integer key, e.g. 2022-09-01 -> 20220901."""
    return (ts.dt.year * 10_000 + ts.dt.month * 100 + ts.dt.day).astype("int64")


def build_dim_date(fact: pd.DataFrame) -> pd.DataFrame:
    """Every day from the first to the last event, with no gaps."""
    days = pd.Series(pd.date_range(fact["event_date"].min(), fact["event_date"].max(), freq="D"))
    return pd.DataFrame({
        "date_key": date_key(days),
        "date": days.dt.date,  # plain date, no time part
        "year": days.dt.year.astype("int64"),
        "month": days.dt.month.astype("int64"),
        "month_name": days.dt.month_name(),
        "day": days.dt.day.astype("int64"),
        "day_of_week": (days.dt.day_of_week + 1).astype("int64"),  # 1 = Monday
        "day_name": days.dt.day_name(),
        "is_weekend": days.dt.day_of_week >= 5,
    })


def build_dim_currency(fact: pd.DataFrame) -> pd.DataFrame:
    """Every currency code used on either side of a transaction."""
    codes = sorted(set(fact["currency_sent"]) | set(fact["currency_received"]))
    return pd.DataFrame({
        "currency_code": codes,
        "currency_name": [CURRENCY_NAMES.get(c, c) for c in codes],
        "is_crypto": [c in CRYPTO_CODES for c in codes],
        "is_iso4217": [c not in NON_ISO_CODES for c in codes],
    })


def build_dim_party(fact: pd.DataFrame) -> pd.DataFrame:
    """
    One row per party key seen as payer or payee, with activity counts.

    IBM parties are bank accounts. PaySim wallet IDs start with C (customer)
    or M (merchant).
    """
    sides = []
    for side, direction in (("payer", "out"), ("payee", "in")):
        part = fact[["source_system", f"{side}_party_key", f"{side}_bank_id", f"{side}_account_id", "event_ts"]]
        part = part.set_axis(["source_system", "party_key", "bank_id", "account_id", "event_ts"], axis=1)
        sides.append(part.assign(direction=direction))
    both = pd.concat(sides, ignore_index=True)

    dim = both.groupby("party_key", sort=True).agg(
        source_system=("source_system", "first"),
        bank_id=("bank_id", "first"),
        account_id=("account_id", "first"),
        first_seen_ts=("event_ts", "min"),
        last_seen_ts=("event_ts", "max"),
    )
    counts = pd.crosstab(both["party_key"], both["direction"]).reindex(columns=["out", "in"], fill_value=0)
    dim = dim.join(counts.set_axis(["txn_out_count", "txn_in_count"], axis=1)).reset_index()

    is_ibm = dim["source_system"] == "IBM_AML"
    is_merchant = dim["account_id"].str.startswith("M")
    dim.insert(2, "party_type", "CUSTOMER")
    dim.loc[is_merchant, "party_type"] = "MERCHANT"
    dim.loc[is_ibm, "party_type"] = "ACCOUNT"
    return dim.astype({
        "party_key": "string", "source_system": "string", "party_type": "string",
        "bank_id": "Int64", "account_id": "string",
        "txn_out_count": "int64", "txn_in_count": "int64",
    })


def build_gold_fact(fact: pd.DataFrame) -> pd.DataFrame:
    out = fact.assign(
        date_key=date_key(fact["event_ts"]),
        is_cross_currency=fact["currency_sent"] != fact["currency_received"],
        is_self_transfer=fact["payer_party_key"] == fact["payee_party_key"],
    )
    return out[GOLD_FACT_COLUMNS].astype({"is_cross_currency": "boolean", "is_self_transfer": "boolean"})


def build_gold(fact: pd.DataFrame) -> dict[str, pd.DataFrame]:
    """Build every Gold table from a canonical Silver fact_transaction."""
    missing = [c for c in CANONICAL_SCHEMA if c not in fact]
    if missing:
        raise ValueError(f"Not a canonical fact_transaction, missing: {missing}")
    tables = {
        "dim_date": build_dim_date(fact),
        "dim_currency": build_dim_currency(fact),
        "dim_party": build_dim_party(fact),
        "fact_transaction": build_gold_fact(fact),
    }
    _check_keys(tables)
    return tables


def _check_keys(t: dict[str, pd.DataFrame]) -> None:
    """Every fact row must join to every dimension (star-schema integrity)."""
    f = t["fact_transaction"]
    checks = {
        "date_key": f["date_key"].isin(t["dim_date"]["date_key"]),
        "payer_party_key": f["payer_party_key"].isin(t["dim_party"]["party_key"]),
        "payee_party_key": f["payee_party_key"].isin(t["dim_party"]["party_key"]),
        "currency_sent": f["currency_sent"].isin(t["dim_currency"]["currency_code"]),
        "currency_received": f["currency_received"].isin(t["dim_currency"]["currency_code"]),
    }
    broken = {k: int((~ok).sum()) for k, ok in checks.items() if not ok.all()}
    if broken:
        raise ValueError(f"Gold fact rows without a matching dimension row: {broken}")
    for name, key in (("dim_date", "date_key"), ("dim_currency", "currency_code"), ("dim_party", "party_key")):
        if not t[name][key].is_unique:
            raise ValueError(f"{name}.{key} is not unique")


def build_gold_alerts(
    fact: pd.DataFrame, ranked: pd.DataFrame, links: pd.DataFrame, rates: dict[str, float],
) -> dict[str, pd.DataFrame]:
    """
    Alert tables from Silver, the ranked alerts (score_alerts plus is_suspicious,
    is_holdout and ml_rank_in_day) and the links from run_rules().

    direction is seen from the alerted party: OUT when it pays, IN when it is paid.
    """
    alerts = ranked.assign(date_key=date_key(pd.to_datetime(ranked["alert_date"])))[GOLD_ALERT_COLUMNS]

    keys = ["rule_id", "party_key", "alert_date"]
    tx = fact[["transaction_id", "event_ts", "txn_type", "payer_party_key", "payee_party_key"]].assign(amount_usd=to_usd(fact, rates))
    linked = (
        links.merge(ranked[keys + ["alert_id", "ml_top_transaction_id"]], on=keys, how="left", validate="many_to_one")
        .merge(tx, on="transaction_id", how="left", validate="many_to_one")
    )
    if linked[["alert_id", "event_ts"]].isna().any().any():
        raise ValueError("Some links have no matching alert or transaction")
    pays = linked["party_key"] == linked["payer_party_key"]
    linked["direction"] = pays.map({True: "OUT", False: "IN"})
    linked["counterparty_key"] = linked["payee_party_key"].where(pays, linked["payer_party_key"])
    linked["is_top_transaction"] = linked["transaction_id"] == linked["ml_top_transaction_id"]

    return {
        "dim_rule": pd.DataFrame([(r, *RULES[r]) for r in RULE_IDS], columns=["rule_id", "rule_name", "typology"]),
        "fact_alert": alerts.reset_index(drop=True),
        "fact_alert_transaction": linked[GOLD_ALERT_TXN_COLUMNS]
        .sort_values(["alert_id", "event_ts", "transaction_id"], ignore_index=True),
    }
