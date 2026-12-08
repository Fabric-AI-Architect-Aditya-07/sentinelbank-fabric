"""
Transaction events for the real-time path (ADR-004).

One event per silver.fact_transaction row: a flat JSON object with the same
column names, plus schema_version and emitted_at. Timestamps are ISO 8601 UTC
strings ("2022-09-01T00:25:00Z"), dates are "YYYY-MM-DD", missing values are
null. to_events() and events_to_frame() round-trip exactly.

    events = list(to_events(fact))
    line = encode(events[0])                       # one JSON Lines row
    back = events_to_frame(decode(l) for l in lines)
"""

from __future__ import annotations

import json
from typing import Any, Iterable, Iterator

import pandas as pd

from sentinelbank.canonical import CANONICAL_COLUMNS, CANONICAL_SCHEMA, conform

SCHEMA_VERSION = 1
TS_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
DATE_FORMAT = "%Y-%m-%d"
ENVELOPE = ["schema_version", "emitted_at"]
EVENT_FIELDS = ENVELOPE + CANONICAL_COLUMNS

# Event-time order: a consumer never sees a day's events out of order.
ORDER = ["event_ts", "source_system", "source_row_number"]

Event = dict[str, Any]


def _python_values(frame: pd.DataFrame) -> pd.DataFrame:
    """Columns as plain Python values (str, int, float, bool, None) for JSON."""
    out = pd.DataFrame(index=frame.index)
    for col in CANONICAL_COLUMNS:
        s = frame[col]
        if col == "event_date":
            values = s.dt.strftime(DATE_FORMAT)
        elif CANONICAL_SCHEMA[col].startswith("datetime"):
            values = s.dt.strftime(TS_FORMAT)
        else:
            values = s
        values = values.astype(object)
        out[col] = values.where(s.notna(), None)
    return out


def to_events(fact: pd.DataFrame) -> Iterator[Event]:
    """Yield one event per row, in event-time order. emitted_at is set by the sender."""
    ordered = conform(fact).sort_values(ORDER, kind="stable")
    for record in _python_values(ordered).to_dict("records"):
        yield {"schema_version": SCHEMA_VERSION, "emitted_at": None, **record}


def encode(event: Event) -> str:
    """One compact JSON line, keys in canonical order."""
    return json.dumps({k: event.get(k) for k in EVENT_FIELDS}, separators=(",", ":"), allow_nan=False)


def decode(line: str) -> Event:
    event = json.loads(line)
    version = event.get("schema_version")
    if version != SCHEMA_VERSION:
        raise ValueError(f"Unsupported event schema_version: {version!r}")
    return event


def events_to_frame(events: Iterable[Event]) -> pd.DataFrame:
    """Turn events back into a canonical fact_transaction frame (envelope dropped)."""
    frame = pd.DataFrame(list(events), columns=EVENT_FIELDS)
    for col in ("transaction_id", "event_ts"):
        if frame[col].isna().any():
            raise ValueError(f"Event without {col}")
    frame["event_ts"] = pd.to_datetime(frame["event_ts"], format=TS_FORMAT)
    frame["event_date"] = pd.to_datetime(frame["event_date"], format=DATE_FORMAT)
    for col, dtype in CANONICAL_SCHEMA.items():
        if dtype == "float64":
            frame[col] = pd.to_numeric(frame[col]).astype(float)  # null -> NaN
    return conform(frame)
