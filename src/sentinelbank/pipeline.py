"""
Pipeline steps shared by the local scripts and the Fabric notebooks (ADR-009).

    fact, report = build_silver_from_frames([map_ibm_aml(raw)])
    ranked, links, model = rank_alerts(fact, DEFAULT_TRAIN_UNTIL)
    tables = build_gold_tables(fact)          # star schema + ranked alert tables
"""

from __future__ import annotations

import pandas as pd

from sentinelbank.canonical import combine
from sentinelbank.features import transaction_features
from sentinelbank.fx import implied_usd_rates
from sentinelbank.gold import build_gold, build_gold_alerts
from sentinelbank.quality import assert_quality
from sentinelbank.rerank import LogisticModel, label_alerts, score_alerts
from sentinelbank.rules import run_rules

DEFAULT_TRAIN_UNTIL = "2022-09-06"


def build_silver_from_frames(facts: list[pd.DataFrame], log=print) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Combine mapped sources and run the data quality checks (raises if any fails)."""
    if not facts:
        raise ValueError("Give at least one source")
    fact = combine(*facts)
    return fact, assert_quality(fact, log)


def rank_alerts(fact: pd.DataFrame, train_until: str = DEFAULT_TRAIN_UNTIL, l2: float = 1.0) -> tuple[pd.DataFrame, pd.DataFrame, LogisticModel]:
    """Run the rules and rank their alerts (ADR-005). Returns (ranked alerts, alert-transaction links, fitted model)."""
    rates = implied_usd_rates(fact)
    alerts, links = run_rules(fact, rates)
    X = transaction_features(fact, rates)

    by_id = fact.assign(transaction_id=fact["transaction_id"].astype("string")).set_index("transaction_id")
    cutoff = pd.Timestamp(train_until)
    train = (pd.to_datetime(by_id["event_date"]) <= cutoff).reindex(X.index).to_numpy()
    labels = by_id["is_suspicious"].fillna(False).astype(bool).reindex(X.index)

    model = LogisticModel(l2=l2).fit(X[train], labels[train])
    ranked = score_alerts(alerts, links, model.predict_proba(X))
    ranked["is_suspicious"] = label_alerts(alerts, links, fact).to_numpy()
    ranked["is_holdout"] = pd.to_datetime(ranked["alert_date"]) > cutoff
    ranked = ranked.sort_values(["alert_date", "ml_score", "alert_id"], ascending=[True, False, True], ignore_index=True)
    ranked["ml_rank_in_day"] = ranked.groupby("alert_date").cumcount() + 1
    return ranked, links, model


def build_gold_tables(fact: pd.DataFrame, train_until: str = DEFAULT_TRAIN_UNTIL) -> dict[str, pd.DataFrame]:
    """Every Gold table: dimensions, transactions, rules and ranked alerts."""
    tables = build_gold(fact)
    ranked, links, _ = rank_alerts(fact, train_until)
    tables.update(build_gold_alerts(fact, ranked, links, implied_usd_rates(fact)))
    return tables
