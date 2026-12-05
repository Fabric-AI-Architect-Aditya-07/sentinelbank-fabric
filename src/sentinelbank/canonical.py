"""
Map source transactions to the canonical Silver model, silver.fact_transaction.

This is the pandas reference implementation of the rules in
docs/adr/ADR-002-canonical-transaction-model.md. Column meanings are in
docs/data-dictionary/fact_transaction.md. The Fabric notebooks apply the same
rules in PySpark; tests here pin the behaviour down.

    import pandas as pd
    from sentinelbank.canonical import combine, map_ibm_aml, map_paysim

    ibm = map_ibm_aml(pd.read_csv("data/sample/aml_trans_sample.csv", dtype=str))
    paysim = map_paysim(pd.read_csv("data/raw/PaySim.csv", dtype=str))
    fact = combine(ibm, paysim)
"""

from __future__ import annotations

import hashlib

import pandas as pd

# Column name -> pandas dtype, in table order (see the data dictionary).
CANONICAL_SCHEMA: dict[str, str] = {
    "transaction_id": "string",
    "source_system": "string",
    "source_row_number": "Int64",
    "channel": "string",
    "event_ts": "datetime64[ns]",
    "event_date": "datetime64[ns]",
    "txn_type": "string",
    "source_txn_type": "string",
    "payer_party_key": "string",
    "payer_bank_id": "Int64",
    "payer_account_id": "string",
    "payee_party_key": "string",
    "payee_bank_id": "Int64",
    "payee_account_id": "string",
    "payee_party_type": "string",
    "amount_sent": "float64",
    "currency_sent": "string",
    "amount_received": "float64",
    "currency_received": "string",
    "payer_balance_before": "float64",
    "payer_balance_after": "float64",
    "payee_balance_before": "float64",
    "payee_balance_after": "float64",
    "is_suspicious": "boolean",
    "is_flagged_by_source": "boolean",
}
CANONICAL_COLUMNS = list(CANONICAL_SCHEMA)

# ---------- IBM AML ----------

IBM_SOURCE = "IBM_AML"
IBM_ID_PREFIX = "IBM-"

# Raw header has two columns called "Account"; pandas reads the second as "Account.1".
IBM_COLUMNS = [
    "Timestamp", "From Bank", "Account", "To Bank", "Account.1",
    "Amount Received", "Receiving Currency", "Amount Paid",
    "Payment Currency", "Payment Format", "Is Laundering",
]

IBM_CURRENCY_CODES: dict[str, str] = {
    "US Dollar": "USD",
    "Euro": "EUR",
    "UK Pound": "GBP",
    "Swiss Franc": "CHF",
    "Canadian Dollar": "CAD",
    "Australian Dollar": "AUD",
    "Mexican Peso": "MXN",
    "Yen": "JPY",
    "Ruble": "RUB",
    "Rupee": "INR",
    "Yuan": "CNY",
    "Shekel": "ILS",
    "Saudi Riyal": "SAR",
    "Brazil Real": "BRL",
    "Bitcoin": "XBT",  # no ISO 4217 code exists; XBT is the common market code
}

IBM_TXN_TYPES: dict[str, str] = {
    "ACH": "ACH",
    "Cheque": "CHEQUE",
    "Credit Card": "CARD",
    "Cash": "CASH",
    "Wire": "WIRE",
    "Bitcoin": "CRYPTO",
    "Reinvestment": "REINVESTMENT",
}

# ---------- PaySim ----------

PAYSIM_SOURCE = "PAYSIM"
PAYSIM_ID_PREFIX = "PS-"

PAYSIM_COLUMNS = [
    "step", "type", "amount", "nameOrig", "oldbalanceOrg", "newbalanceOrig",
    "nameDest", "oldbalanceDest", "newbalanceDest", "isFraud", "isFlaggedFraud",
]

PAYSIM_TXN_TYPES: dict[str, str] = {
    t: t for t in ("CASH_IN", "CASH_OUT", "DEBIT", "PAYMENT", "TRANSFER")
}

# Assumptions, documented in the data dictionary. Change them here only.
PAYSIM_EPOCH = pd.Timestamp("2022-09-01 00:00")  # step 1 = this hour; lines up with IBM HI-Small
PAYSIM_CURRENCY = "USD"  # PaySim names no currency


# ---------- shared helpers ----------

def deterministic_ids(raw: pd.DataFrame, columns: list[str], prefix: str) -> pd.Series:
    """
    Build stable transaction IDs from the source fields.

    Identical rows get an occurrence number (0, 1, ...) in the hash, so every
    ID is unique and re-reading or re-ordering the file gives the same IDs.
    """
    parts = raw[columns].astype(str)
    natural = parts.iloc[:, 0].str.cat(parts.iloc[:, 1:], sep="|")
    occurrence = natural.groupby(natural).cumcount().astype(str)
    keys = natural + "#" + occurrence
    return pd.Series(
        [prefix + hashlib.sha1(k.encode("utf-8")).hexdigest()[:20] for k in keys],
        index=raw.index,
    )


def map_values(values: pd.Series, mapping: dict[str, str], what: str) -> pd.Series:
    """Map raw codes to canonical ones. Unknown values stop the load."""
    unknown = sorted(set(values.dropna()) - set(mapping))
    if unknown or values.isna().any():
        raise ValueError(f"Unknown {what}: {unknown or 'missing value'}")
    return values.map(mapping)


def conform(frame: pd.DataFrame) -> pd.DataFrame:
    """Put columns in canonical order with canonical dtypes."""
    missing = [c for c in CANONICAL_COLUMNS if c not in frame]
    if missing:
        raise ValueError(f"Missing canonical columns: {missing}")
    return frame[CANONICAL_COLUMNS].astype(CANONICAL_SCHEMA).reset_index(drop=True)


def _flag(values: pd.Series, column: str) -> pd.Series:
    bad = sorted(set(values.dropna()) - {"0", "1"})
    if bad or values.isna().any():
        raise ValueError(f"{column} must be 0 or 1, found: {bad or 'missing value'}")
    return values == "1"


# ---------- IBM AML ----------

def map_ibm_aml(raw: pd.DataFrame) -> pd.DataFrame:
    """
    Map IBM AML transactions (read with dtype=str) to the canonical model.

    Rows keep their file order; source_row_number is the 1-based position.
    """
    missing = [c for c in IBM_COLUMNS if c not in raw]
    if missing:
        raise ValueError(f"Not an IBM AML transactions file, missing: {missing}")

    raw = raw[IBM_COLUMNS].apply(lambda s: s.str.strip()).reset_index(drop=True)
    from_bank = raw["From Bank"].astype(int)
    to_bank = raw["To Bank"].astype(int)
    event_ts = pd.to_datetime(raw["Timestamp"], format="%Y/%m/%d %H:%M")

    out = pd.DataFrame({
        "transaction_id": deterministic_ids(raw, IBM_COLUMNS, IBM_ID_PREFIX),
        "source_system": IBM_SOURCE,
        "source_row_number": range(1, len(raw) + 1),
        "channel": "CORE_BANKING",
        "event_ts": event_ts,
        "event_date": event_ts.dt.normalize(),
        "txn_type": map_values(raw["Payment Format"], IBM_TXN_TYPES, "IBM payment format"),
        "source_txn_type": raw["Payment Format"],
        "payer_party_key": "IBM:" + from_bank.astype(str) + ":" + raw["Account"],
        "payer_bank_id": from_bank,
        "payer_account_id": raw["Account"],
        "payee_party_key": "IBM:" + to_bank.astype(str) + ":" + raw["Account.1"],
        "payee_bank_id": to_bank,
        "payee_account_id": raw["Account.1"],
        "payee_party_type": "ACCOUNT",
        "amount_sent": raw["Amount Paid"].astype(float),
        "currency_sent": map_values(raw["Payment Currency"], IBM_CURRENCY_CODES, "IBM currency"),
        "amount_received": raw["Amount Received"].astype(float),
        "currency_received": map_values(raw["Receiving Currency"], IBM_CURRENCY_CODES, "IBM currency"),
        "payer_balance_before": float("nan"),
        "payer_balance_after": float("nan"),
        "payee_balance_before": float("nan"),
        "payee_balance_after": float("nan"),
        "is_suspicious": _flag(raw["Is Laundering"], "Is Laundering"),
        "is_flagged_by_source": pd.NA,
    })
    return conform(out)


# ---------- PaySim ----------

def map_paysim(
    raw: pd.DataFrame,
    epoch: pd.Timestamp = PAYSIM_EPOCH,
    currency: str = PAYSIM_CURRENCY,
) -> pd.DataFrame:
    """
    Map PaySim transactions (read with dtype=str) to the canonical model.

    step is hours since the simulation started, so event_ts = epoch + (step - 1) h.
    Merchant ("M...") balances are always 0 in PaySim, so they become null.
    """
    missing = [c for c in PAYSIM_COLUMNS if c not in raw]
    if missing:
        raise ValueError(f"Not a PaySim file, missing: {missing}")

    raw = raw[PAYSIM_COLUMNS].apply(lambda s: s.str.strip()).reset_index(drop=True)
    step = raw["step"].astype(int)
    if (step < 1).any():
        raise ValueError("PaySim step must be 1 or more")
    event_ts = epoch + pd.to_timedelta(step - 1, unit="h")
    amount = raw["amount"].astype(float)
    payee_is_merchant = raw["nameDest"].str.startswith("M")

    def payee_balance(column: str) -> pd.Series:
        return raw[column].astype(float).mask(payee_is_merchant)

    out = pd.DataFrame({
        "transaction_id": deterministic_ids(raw, PAYSIM_COLUMNS, PAYSIM_ID_PREFIX),
        "source_system": PAYSIM_SOURCE,
        "source_row_number": range(1, len(raw) + 1),
        "channel": "MOBILE_WALLET",
        "event_ts": event_ts,
        "event_date": event_ts.dt.normalize(),
        "txn_type": map_values(raw["type"], PAYSIM_TXN_TYPES, "PaySim type"),
        "source_txn_type": raw["type"],
        "payer_party_key": "PAYSIM:" + raw["nameOrig"],
        "payer_bank_id": pd.NA,
        "payer_account_id": raw["nameOrig"],
        "payee_party_key": "PAYSIM:" + raw["nameDest"],
        "payee_bank_id": pd.NA,
        "payee_account_id": raw["nameDest"],
        "payee_party_type": payee_is_merchant.map({True: "MERCHANT", False: "CUSTOMER"}),
        "amount_sent": amount,
        "currency_sent": currency,
        "amount_received": amount,
        "currency_received": currency,
        "payer_balance_before": raw["oldbalanceOrg"].astype(float),
        "payer_balance_after": raw["newbalanceOrig"].astype(float),
        "payee_balance_before": payee_balance("oldbalanceDest"),
        "payee_balance_after": payee_balance("newbalanceDest"),
        "is_suspicious": _flag(raw["isFraud"], "isFraud"),
        "is_flagged_by_source": _flag(raw["isFlaggedFraud"], "isFlaggedFraud"),
    })
    return conform(out)


# ---------- both sources ----------

def combine(*facts: pd.DataFrame) -> pd.DataFrame:
    """Stack canonical frames from any sources into one fact_transaction table."""
    combined = pd.concat([conform(f) for f in facts], ignore_index=True)
    dupes = combined["transaction_id"][combined["transaction_id"].duplicated()]
    if not dupes.empty:
        raise ValueError(f"Duplicate transaction_id across sources: {dupes.head(5).tolist()}")
    return combined
