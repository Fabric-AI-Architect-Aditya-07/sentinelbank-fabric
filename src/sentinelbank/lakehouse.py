"""
Delta tables in the Lakehouse (ADR-009), with `deltalake`; no Spark needed.

In a Fabric notebook the default Lakehouse is mounted at /lakehouse/default;
locally any folder works the same way.

    lake = Lakehouse("/lakehouse/default")
    lake.write("silver_fact_transaction", fact)
    fact = lake.read("silver_fact_transaction")
"""

from __future__ import annotations

import re
import warnings
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

BRONZE_COLUMNS = ["_source_file", "_row_number", "_ingested_at"]


def _to_delta(frame: pd.DataFrame) -> pd.DataFrame:
    """Naive timestamps become UTC microseconds (Delta `timestamp`); nullable types become plain Arrow types."""
    out = frame.copy()
    for col in out.columns:
        s = out[col]
        if pd.api.types.is_datetime64_any_dtype(s):
            s = s.dt.tz_localize("UTC") if s.dt.tz is None else s.dt.tz_convert("UTC")
            out[col] = s.astype("datetime64[us, UTC]")
        elif isinstance(s.dtype, pd.StringDtype):
            out[col] = s.astype(object).where(s.notna(), None)
    return out


def _from_delta(frame: pd.DataFrame) -> pd.DataFrame:
    for col in frame.columns:
        if isinstance(frame[col].dtype, pd.DatetimeTZDtype):
            frame[col] = frame[col].dt.tz_convert("UTC").dt.tz_localize(None).astype("datetime64[ns]")
    return frame


class Lakehouse:
    def __init__(self, root: str | Path):
        self.root = Path(root)

    def path(self, table: str) -> Path:
        if not table.replace("_", "").isalnum():
            raise ValueError(f"Bad table name {table!r}")
        return self.root / "Tables" / table

    def exists(self, table: str) -> bool:
        return (self.path(table) / "_delta_log").is_dir()

    def write(self, table: str, frame: pd.DataFrame, predicate: str | None = None) -> None:
        """Overwrite the table, or only the rows matching predicate (e.g. one source file)."""
        from deltalake import write_deltalake

        path = self.path(table)
        path.parent.mkdir(parents=True, exist_ok=True)
        kwargs = {"predicate": predicate} if predicate and self.exists(table) else {}
        write_deltalake(str(path), _to_delta(frame), mode="overwrite", schema_mode=None if kwargs else "overwrite", **kwargs)

    def read(self, table: str) -> pd.DataFrame:
        from deltalake import DeltaTable

        if not self.exists(table):
            raise FileNotFoundError(f"No Delta table {table} under {self.root}")
        with warnings.catch_warnings():
            # deltalake 1.7+ prefers engine="datafusion"; the pyarrow read works on every 1.x.
            warnings.filterwarnings("ignore", "The pyarrow engine", DeprecationWarning)
            arrow = DeltaTable(str(self.path(table))).to_pyarrow_table()
        return _from_delta(arrow.to_pandas())

    def history(self, table: str) -> list[dict]:
        from deltalake import DeltaTable

        return list(DeltaTable(str(self.path(table))).history())


SOURCE_COLUMNS = {   # source column names as pandas reads them (IBM repeats "Account")
    "ibm_aml": ["Timestamp", "From Bank", "Account", "To Bank", "Account.1", "Amount Received",
                "Receiving Currency", "Amount Paid", "Payment Currency", "Payment Format", "Is Laundering"],
    "paysim": ["step", "type", "amount", "nameOrig", "oldbalanceOrg", "newbalanceOrig",
               "nameDest", "oldbalanceDest", "newbalanceDest", "isFraud", "isFlaggedFraud"],
}


def bronze_name(column: str) -> str:
    """Delta- and Spark-safe column name: 'Account.1' -> 'account_1', 'nameOrig' -> 'nameorig'."""
    return re.sub(r"[^0-9a-z]+", "_", column.lower()).strip("_")


def bronze(raw: pd.DataFrame, source_file: str, ingested_at: datetime | None = None) -> pd.DataFrame:
    """Source rows as text with safe column names, plus where and when they came from."""
    names = [bronze_name(c) for c in raw.columns]
    if len(set(names)) != len(names):
        raise ValueError(f"Columns clash once made safe: {names}")
    out = raw.astype(object).where(raw.notna(), None).astype("string")
    out.columns = names
    out["_source_file"] = source_file
    out["_row_number"] = range(1, len(raw) + 1)
    stamp = pd.Timestamp(ingested_at or datetime.now(timezone.utc))
    out["_ingested_at"] = (stamp.tz_localize("UTC") if stamp.tz is None else stamp.tz_convert("UTC")).tz_localize(None)
    return out


def unbronze(table: pd.DataFrame, columns: list[str]) -> pd.DataFrame:
    """Back to the source columns (original names, text, file order), ready for the canonical mappings."""
    ordered = table.sort_values(["_source_file", "_row_number"], kind="stable").reset_index(drop=True)
    missing = [c for c in columns if bronze_name(c) not in ordered]
    if missing:
        raise ValueError(f"Bronze table is missing source columns: {missing}")
    out = ordered[[bronze_name(c) for c in columns]].astype(object)
    out.columns = columns
    return out.where(out.notna(), None)
