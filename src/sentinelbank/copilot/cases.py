"""
Read-only case data for the investigator copilot (ADR-007).

Every method returns plain JSON-ready dicts, limited to the caller's scope,
and never includes the ground-truth label.

    store = CaseStore.build(fact, Scope.parse("all"))
    store.list_alerts(limit=5)
    store.get_alert("ALR-...")
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import pandas as pd

from sentinelbank.features import transaction_features
from sentinelbank.fx import implied_usd_rates
from sentinelbank.gold import build_gold, build_gold_alerts

MAX_ALERTS = 50
MAX_TRANSACTIONS = 25
REASONS = 3
# Never leave the server (ADR-007): the label, and which alerts were held out from training.
WITHHELD = ("is_suspicious", "is_holdout")

FEATURE_TEXT = {
    "amount_usd": "amount in USD",
    "cross_bank": "payer and payee at different banks",
    "cross_currency": "paid and received in different currencies",
    "round_amount": "round amount (multiple of 100)",
    "new_pair": "first payment from this payer to this payee",
    "payer_day_txns": "payments the payer made that day",
    "payer_day_payees": "distinct payees the payer paid that day",
    "payer_day_out_usd": "USD the payer sent that day",
    "payee_day_txns": "payments the payee received that day",
    "payee_day_payers": "distinct payers who paid the payee that day",
    "payee_day_in_usd": "USD the payee received that day",
    "payee_pays_out_same_day": "payee also paid money out that day",
}


class NotFound(LookupError):
    """Unknown, or outside the caller's scope: the two are not told apart."""


@dataclass(frozen=True)
class Scope:
    """Which parties the caller may see, as in the semantic model roles (ADR-006)."""

    banks: frozenset[int] | None = None   # None = every bank
    wallets: bool = True

    @classmethod
    def parse(cls, text: str) -> "Scope":
        """'all' (AML Manager), 'wallets' (Wallet Investigator) or bank IDs such as '10,70' (Bank Investigator)."""
        text = (text or "").strip().lower()
        if text == "all":
            return cls()
        if text == "wallets":
            return cls(banks=frozenset(), wallets=True)
        try:
            banks = frozenset(int(b) for b in text.split(",") if b.strip())
        except ValueError:
            raise ValueError(f"Scope must be 'all', 'wallets' or bank IDs like '10,70', not {text!r}") from None
        if not banks:
            raise ValueError("Scope is empty: use 'all', 'wallets' or bank IDs like '10,70'")
        return cls(banks=banks, wallets=False)

    def visible(self, parties: pd.DataFrame) -> pd.Series:
        wallet = parties["source_system"] == "PAYSIM"
        if self.banks is None:
            bank = parties["source_system"] == "IBM_AML"
        else:
            bank = (parties["source_system"] == "IBM_AML") & parties["bank_id"].isin(list(self.banks))
        return (bank | (wallet & self.wallets)).fillna(False).astype(bool)


def _clean(value: Any) -> Any:
    """numpy and pandas scalars to plain JSON values."""
    if value is None or value is pd.NA or value is pd.NaT:
        return None
    if isinstance(value, pd.Timestamp):
        return value.strftime("%Y-%m-%d %H:%M")
    if hasattr(value, "item"):
        value = value.item()
    if isinstance(value, float):
        return None if math.isnan(value) else round(value, 4)
    return value


def _records(frame: pd.DataFrame) -> list[dict[str, Any]]:
    return [{k: _clean(v) for k, v in row.items()} for row in frame.to_dict("records")]


class CaseStore:
    def __init__(self, alerts, alert_txns, parties, rules, features, model, scope: Scope):
        visible = set(parties.loc[scope.visible(parties), "party_key"])
        self.alerts = alerts[alerts["party_key"].isin(visible)].drop(columns=list(WITHHELD), errors="ignore")
        self.alert_txns = alert_txns[alert_txns["alert_id"].isin(set(self.alerts["alert_id"]))]
        self.parties = parties[parties["party_key"].isin(visible)].set_index("party_key")
        self.rules = rules.set_index("rule_id")
        self.features = features[features.index.isin(set(self.alert_txns["transaction_id"]))]
        self.model = model
        self.scope = scope

    @classmethod
    def build(cls, fact: pd.DataFrame, scope: Scope, train_until: str | None = None) -> "CaseStore":
        """Case data from Silver, with the same steps as build_gold.py."""
        import sys
        from pathlib import Path

        sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts"))
        from rerank_alerts import DEFAULT_TRAIN_UNTIL, rank_alerts

        rates = implied_usd_rates(fact)
        ranked, links, model = rank_alerts(fact, train_until or DEFAULT_TRAIN_UNTIL)
        gold = build_gold(fact)
        tables = build_gold_alerts(fact, ranked, links, rates)
        alerts = tables["fact_alert"].assign(alert_date=pd.to_datetime(ranked["alert_date"]).dt.strftime("%Y-%m-%d").to_numpy())
        return cls(alerts, tables["fact_alert_transaction"], gold["dim_party"], tables["dim_rule"],
                   transaction_features(fact, rates), model, scope)

    # ---- tools -------------------------------------------------------------

    def list_alerts(self, date: str | None = None, rule_id: str | None = None, limit: int = 10) -> dict[str, Any]:
        """One day's queue, highest priority first. date defaults to the latest day with alerts."""
        limit = max(1, min(int(limit), MAX_ALERTS))
        alerts = self.alerts
        if rule_id:
            if rule_id not in self.rules.index:
                raise NotFound(f"Unknown rule {rule_id!r}; rules are {', '.join(self.rules.index)}")
            alerts = alerts[alerts["rule_id"] == rule_id]
        if alerts.empty:
            return {"date": date, "total_alerts": 0, "alerts": []}
        date = date or alerts["alert_date"].max()
        day = alerts[alerts["alert_date"] == date].sort_values(["ml_rank_in_day", "alert_id"])
        shown = day.head(limit)[["alert_id", "ml_rank_in_day", "rule_id", "party_key", "txn_count", "total_amount_usd", "ml_score"]]
        return {"date": date, "total_alerts": len(day), "alerts": _records(shown.rename(columns={"ml_rank_in_day": "rank"}))}

    def get_alert(self, alert_id: str) -> dict[str, Any]:
        """One case: the alert, its rule, the party, linked transactions and the reasons for its score."""
        match = self.alerts[self.alerts["alert_id"] == alert_id]
        if match.empty:
            raise NotFound(f"No alert {alert_id!r}")
        alert = _records(match.drop(columns="date_key"))[0]
        alert["rank"] = alert.pop("ml_rank_in_day")
        txns = self.alert_txns[self.alert_txns["alert_id"] == alert_id]
        txns = txns.sort_values(["is_top_transaction", "amount_usd", "transaction_id"], ascending=[False, False, True])
        rule = self.rules.loc[alert["rule_id"]]
        return {
            "alert": alert,
            "rule": {"rule_id": alert["rule_id"], "name": rule["rule_name"], "typology": rule["typology"]},
            "party": self._party(alert["party_key"]),
            "transactions_total": len(txns),
            "transactions": _records(txns.head(MAX_TRANSACTIONS).drop(columns="alert_id")),
            "score_reasons": self.explain_transaction(alert["ml_top_transaction_id"]),
        }

    def get_party(self, party_key: str) -> dict[str, Any]:
        """A party's activity and its alerts, newest first."""
        party = self._party(party_key)
        alerts = self.alerts[self.alerts["party_key"] == party_key].sort_values(["alert_date", "alert_id"], ascending=[False, True])
        party["alerts"] = _records(alerts.head(MAX_ALERTS)[["alert_id", "alert_date", "rule_id", "ml_rank_in_day", "ml_score"]]
                                   .rename(columns={"ml_rank_in_day": "rank"}))
        return party

    def explain_transaction(self, transaction_id: str) -> dict[str, Any]:
        """The features that raised and lowered one alerted transaction's score."""
        if transaction_id not in self.features.index:
            raise NotFound(f"No alerted transaction {transaction_id!r}")
        row = self.features.loc[[transaction_id]]
        parts = self.model.contributions(row).iloc[0].sort_values()

        def reason(feature: str) -> dict[str, Any]:
            value = float(row.iloc[0][feature])
            name = feature.removeprefix("log_")
            if feature.startswith("log_"):
                value = math.expm1(value)   # back to the real count or amount
            text = FEATURE_TEXT.get(name) or f"payment type is {name.removeprefix('type_').upper()}"
            shown: Any = _clean(value)
            if not feature.startswith("log_"):   # yes/no feature
                shown = "yes" if value else "no"
            return {"feature": name, "meaning": text, "value": shown, "contribution": _clean(parts[feature])}

        return {
            "transaction_id": transaction_id,
            "score": _clean(self.model.predict_proba(row).iloc[0]),
            "raised_by": [reason(f) for f in parts.index[::-1][:REASONS] if parts[f] > 0],
            "lowered_by": [reason(f) for f in parts.index[:REASONS] if parts[f] < 0],
            "note": "Contributions are to the score's log-odds. The score ranks alerts; it is not a probability of laundering.",
        }

    def _party(self, party_key: str) -> dict[str, Any]:
        if party_key not in self.parties.index:
            raise NotFound(f"No party {party_key!r}")
        row = self.parties.loc[[party_key]].reset_index()
        return _records(row)[0]


__all__ = ["CaseStore", "NotFound", "Scope", "MAX_ALERTS", "MAX_TRANSACTIONS"]
