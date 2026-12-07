"""
Rules-only detection baseline (ADR-003), pandas reference implementation.

The same rules run in real time as KQL in fabric/kql/. Thresholds and rule IDs
here and there must match docs/detection-rules.md.

    from sentinelbank.rules import run_rules, evaluate

    alerts, links = run_rules(fact)     # fact = silver.fact_transaction
    metrics = evaluate(links, fact)     # baseline the ML model must beat
"""

from __future__ import annotations

import hashlib

import pandas as pd

from sentinelbank.fx import implied_usd_rates, to_usd

# Thresholds, in USD. Keep in step with docs/detection-rules.md and fabric/kql/.
STRUCTURING_MIN_USD = 8_000.0
STRUCTURING_MAX_USD = 10_000.0        # exclusive
STRUCTURING_MIN_COUNT = 3
FAN_OUT_MIN_PAYEES = 5
FAN_IN_MIN_PAYERS = 5
PASS_THROUGH_MIN_IN_USD = 10_000.0
PASS_THROUGH_OUT_RATIO = (0.8, 1.2)   # out / in, inclusive

RULE_IDS = ["STRUCTURING", "FAN_OUT", "FAN_IN", "PASS_THROUGH"]
LINK_COLUMNS = ["rule_id", "party_key", "alert_date", "transaction_id"]
ALERT_COLUMNS = ["alert_id", "rule_id", "party_key", "alert_date", "txn_count", "total_amount_usd", "transaction_ids"]


def prepare(fact: pd.DataFrame, rates: dict[str, float] | None = None) -> pd.DataFrame:
    """Add amount_usd and drop self-transfers, which no rule looks at."""
    rates = rates or implied_usd_rates(fact)
    tx = fact[["transaction_id", "event_date", "payer_party_key", "payee_party_key", "currency_sent", "amount_sent"]].copy()
    tx["amount_usd"] = to_usd(tx, rates)
    return tx[tx["payer_party_key"] != tx["payee_party_key"]].drop(columns=["currency_sent", "amount_sent"])


def _links(tx: pd.DataFrame, rule_id: str, party_col: str) -> pd.DataFrame:
    return pd.DataFrame({
        "rule_id": rule_id,
        "party_key": tx[party_col].astype("string"),
        "alert_date": tx["event_date"],
        "transaction_id": tx["transaction_id"].astype("string"),
    })


def structuring(tx: pd.DataFrame) -> pd.DataFrame:
    band = tx[(tx["amount_usd"] >= STRUCTURING_MIN_USD) & (tx["amount_usd"] < STRUCTURING_MAX_USD)]
    count = band.groupby(["payer_party_key", "event_date"])["transaction_id"].transform("size")
    return _links(band[count >= STRUCTURING_MIN_COUNT], "STRUCTURING", "payer_party_key")


def fan_out(tx: pd.DataFrame) -> pd.DataFrame:
    payees = tx.groupby(["payer_party_key", "event_date"])["payee_party_key"].transform("nunique")
    return _links(tx[payees >= FAN_OUT_MIN_PAYEES], "FAN_OUT", "payer_party_key")


def fan_in(tx: pd.DataFrame) -> pd.DataFrame:
    payers = tx.groupby(["payee_party_key", "event_date"])["payer_party_key"].transform("nunique")
    return _links(tx[payers >= FAN_IN_MIN_PAYERS], "FAN_IN", "payee_party_key")


def pass_through(tx: pd.DataFrame) -> pd.DataFrame:
    money_in = tx.groupby(["payee_party_key", "event_date"])["amount_usd"].sum().rename_axis(["party", "day"])
    money_out = tx.groupby(["payer_party_key", "event_date"])["amount_usd"].sum().rename_axis(["party", "day"])
    both = pd.concat({"in": money_in, "out": money_out}, axis=1).dropna()
    low, high = PASS_THROUGH_OUT_RATIO
    hit = both[(both["in"] >= PASS_THROUGH_MIN_IN_USD) & (both["out"] >= low * both["in"]) & (both["out"] <= high * both["in"])].index

    incoming = tx[pd.MultiIndex.from_frame(tx[["payee_party_key", "event_date"]]).isin(hit)]
    outgoing = tx[pd.MultiIndex.from_frame(tx[["payer_party_key", "event_date"]]).isin(hit)]
    return pd.concat([
        _links(incoming, "PASS_THROUGH", "payee_party_key"),
        _links(outgoing, "PASS_THROUGH", "payer_party_key"),
    ], ignore_index=True)


def _alert_id(rule_id: str, party_key: str, day: pd.Timestamp) -> str:
    key = f"{rule_id}|{party_key}|{day:%Y-%m-%d}"
    return "ALR-" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:20]


def run_rules(fact: pd.DataFrame, rates: dict[str, float] | None = None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """
    Run every rule. Returns (alerts, links): one row per alert, and one row per
    (alert, transaction) pair for scoring and drill-down.
    """
    tx = prepare(fact, rates)
    links = pd.concat([rule(tx) for rule in (structuring, fan_out, fan_in, pass_through)], ignore_index=True)
    links = links[LINK_COLUMNS].drop_duplicates().reset_index(drop=True)

    if links.empty:
        return pd.DataFrame(columns=ALERT_COLUMNS), links

    usd = tx.set_index("transaction_id")["amount_usd"]
    linked = links.assign(amount_usd=links["transaction_id"].map(usd).to_numpy())
    alerts = (
        linked.sort_values("transaction_id")
        .groupby(["rule_id", "party_key", "alert_date"], sort=False)
        .agg(
            txn_count=("transaction_id", "size"),
            total_amount_usd=("amount_usd", "sum"),
            transaction_ids=("transaction_id", ";".join),
        )
        .reset_index()
    )
    alerts["alert_id"] = [_alert_id(r, p, d) for r, p, d in zip(alerts["rule_id"], alerts["party_key"], alerts["alert_date"])]
    alerts["rule_order"] = alerts["rule_id"].map(RULE_IDS.index)
    alerts = alerts.sort_values(["alert_date", "rule_order", "party_key"]).drop(columns="rule_order")
    alerts = alerts[ALERT_COLUMNS].astype({c: "string" for c in ("alert_id", "rule_id", "party_key", "transaction_ids")})
    return alerts.reset_index(drop=True), links.astype({"rule_id": "string"})


def evaluate(links: pd.DataFrame, fact: pd.DataFrame) -> dict[str, float | int]:
    """
    Score alerts against the ground-truth label (scoring only, never an input).

    alert_precision   share of alerts linked to at least one suspicious transaction
    suspicious_recall share of suspicious transactions linked to at least one alert
    """
    suspicious = set(fact.loc[fact["is_suspicious"].fillna(False).astype(bool), "transaction_id"])
    flagged = links.assign(is_suspicious=links["transaction_id"].isin(suspicious))
    per_alert = flagged.groupby(["rule_id", "party_key", "alert_date"])["is_suspicious"].any()
    caught = set(flagged.loc[flagged["is_suspicious"], "transaction_id"])
    return {
        "alerts": int(len(per_alert)),
        "alerts_with_suspicious": int(per_alert.sum()),
        "alert_precision": float(per_alert.mean()) if len(per_alert) else 0.0,
        "transactions_flagged": int(flagged["transaction_id"].nunique()),
        "suspicious_total": len(suspicious),
        "suspicious_caught": len(caught),
        "suspicious_recall": len(caught) / len(suspicious) if suspicious else 0.0,
    }


def evaluate_by_rule(links: pd.DataFrame, fact: pd.DataFrame) -> pd.DataFrame:
    """evaluate() for each rule on its own, plus an ALL row."""
    rows = [{"rule_id": r, **evaluate(links[links["rule_id"] == r], fact)} for r in RULE_IDS]
    rows.append({"rule_id": "ALL", **evaluate(links, fact)})
    return pd.DataFrame(rows)
