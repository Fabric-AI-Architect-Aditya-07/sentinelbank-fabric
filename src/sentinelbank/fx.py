"""
USD conversion rates implied by the transactions themselves.

IBM AML has cross-currency rows where one side is paid or received in USD.
The simulator uses fixed rates, so the median of amount_usd / amount_other
over those rows recovers each currency's rate to USD. This stands in for ECB
reference rates until the FX pipeline exists (ADR-003).

    rates = implied_usd_rates(fact)          # {"EUR": 1.17178, "USD": 1.0, ...}
    fact["amount_usd"] = to_usd(fact, rates)
"""

from __future__ import annotations

import pandas as pd

BASE = "USD"


def implied_usd_rates(fact: pd.DataFrame) -> dict[str, float]:
    """Rate to USD for every currency in fact, from its own USD cross-currency rows."""
    cross = fact[(fact["currency_sent"] != fact["currency_received"]) & (fact["amount_sent"] > 0) & (fact["amount_received"] > 0)]
    paid_usd = cross[cross["currency_sent"] == BASE]
    recv_usd = cross[cross["currency_received"] == BASE]

    ratios = pd.concat([
        pd.DataFrame({"currency": paid_usd["currency_received"], "rate": paid_usd["amount_sent"] / paid_usd["amount_received"]}),
        pd.DataFrame({"currency": recv_usd["currency_sent"], "rate": recv_usd["amount_received"] / recv_usd["amount_sent"]}),
    ])
    rates = {str(c): float(r) for c, r in ratios.groupby("currency")["rate"].median().items()}
    rates[BASE] = 1.0

    used = set(fact["currency_sent"]) | set(fact["currency_received"])
    missing = sorted(used - set(rates))
    if missing:
        raise ValueError(f"No USD cross-currency rows to derive a rate for: {missing}")
    return rates


def to_usd(fact: pd.DataFrame, rates: dict[str, float]) -> pd.Series:
    """amount_sent converted to USD."""
    rate = fact["currency_sent"].map(rates)
    if rate.isna().any():
        raise ValueError(f"No USD rate for: {sorted(set(fact.loc[rate.isna(), 'currency_sent']))}")
    return (fact["amount_sent"] * rate.astype(float)).rename("amount_usd")
