"""
Transaction features for alert re-ranking (ADR-005).

Every feature is known by the end of the transaction's day, which is when the
daily rules raise their alerts (ADR-003), so scoring an alert never looks
ahead. The ground-truth label is never a feature.

    from sentinelbank.features import transaction_features, FEATURES

    X = transaction_features(fact, rates)   # one row per transaction_id
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from sentinelbank.fx import implied_usd_rates, to_usd

TXN_TYPES = [
    "ACH", "WIRE", "CASH", "CHEQUE", "CARD", "CRYPTO", "REINVESTMENT",   # IBM AML
    "CASH_IN", "CASH_OUT", "DEBIT", "PAYMENT", "TRANSFER",               # PaySim
]

FEATURES = [
    "log_amount_usd",
    *[f"type_{t.lower()}" for t in TXN_TYPES],
    "cross_bank",
    "cross_currency",
    "round_amount",
    "new_pair",
    "log_payer_day_txns",
    "log_payer_day_payees",
    "log_payer_day_out_usd",
    "log_payee_day_txns",
    "log_payee_day_payers",
    "log_payee_day_in_usd",
    "payee_pays_out_same_day",
]


def transaction_features(fact: pd.DataFrame, rates: dict[str, float] | None = None) -> pd.DataFrame:
    """Feature matrix indexed by transaction_id, columns in FEATURES order, all float."""
    rates = rates or implied_usd_rates(fact)
    tx = fact[[
        "transaction_id", "event_ts", "event_date", "txn_type",
        "payer_party_key", "payer_bank_id", "payee_party_key", "payee_bank_id",
        "amount_sent", "currency_sent", "currency_received",
    ]].copy()
    tx["amount_usd"] = to_usd(tx, rates)

    out = pd.DataFrame(index=pd.Index(tx["transaction_id"].astype("string"), name="transaction_id"))
    out["log_amount_usd"] = np.log1p(tx["amount_usd"].clip(lower=0)).to_numpy()
    for t in TXN_TYPES:
        out[f"type_{t.lower()}"] = (tx["txn_type"] == t).to_numpy()
    # PaySim wallets have no bank, so a missing bank on either side is not cross-bank.
    out["cross_bank"] = (tx["payer_bank_id"] != tx["payee_bank_id"]).fillna(False).to_numpy(dtype=bool)
    out["cross_currency"] = (tx["currency_sent"] != tx["currency_received"]).to_numpy()
    out["round_amount"] = ((tx["amount_sent"] % 100 == 0) & (tx["amount_sent"] > 0)).to_numpy()

    # First time this payer pays this payee, judged only on earlier events.
    order = tx.sort_values(["event_ts", "transaction_id"]).index
    seen = tx.loc[order].groupby(["payer_party_key", "payee_party_key"]).cumcount()
    out["new_pair"] = (seen.reindex(tx.index) == 0).to_numpy()

    payer_day = tx.groupby(["payer_party_key", "event_date"])
    payee_day = tx.groupby(["payee_party_key", "event_date"])
    out["log_payer_day_txns"] = np.log1p(payer_day["transaction_id"].transform("size")).to_numpy()
    out["log_payer_day_payees"] = np.log1p(payer_day["payee_party_key"].transform("nunique")).to_numpy()
    out["log_payer_day_out_usd"] = np.log1p(payer_day["amount_usd"].transform("sum").clip(lower=0)).to_numpy()
    out["log_payee_day_txns"] = np.log1p(payee_day["transaction_id"].transform("size")).to_numpy()
    out["log_payee_day_payers"] = np.log1p(payee_day["payer_party_key"].transform("nunique")).to_numpy()
    out["log_payee_day_in_usd"] = np.log1p(payee_day["amount_usd"].transform("sum").clip(lower=0)).to_numpy()

    payers_by_day = pd.MultiIndex.from_frame(tx[["payer_party_key", "event_date"]].drop_duplicates())
    out["payee_pays_out_same_day"] = pd.MultiIndex.from_frame(tx[["payee_party_key", "event_date"]]).isin(payers_by_day)

    return out[FEATURES].astype(float)
