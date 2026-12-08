"""
Local micro-batch consumer for the replayed stream (ADR-004).

Reads events in arrival order, drops repeats (at-least-once delivery), and
runs the detection rules each time a day closes, which happens when the first
event of a later day arrives. The rules use daily windows (ADR-003), so the
alerts equal the batch alerts on the same data.

    detector = MicroBatchDetector(rates)
    for event in events:
        new_alerts = detector.feed(event)  # None until a day closes
    new_alerts = detector.finish()
    detector.alerts                       # every alert raised
"""

from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd

from sentinelbank.events import Event, events_to_frame
from sentinelbank.rules import ALERT_COLUMNS, run_rules


@dataclass
class StreamStats:
    received: int = 0
    duplicates: int = 0
    late: int = 0          # older than the open day, so its day has closed; not scored
    days_closed: int = 0


@dataclass
class MicroBatchDetector:
    rates: dict[str, float]
    stats: StreamStats = field(default_factory=StreamStats)

    def __post_init__(self) -> None:
        self._seen: set[str] = set()
        self._day: str | None = None
        self._buffer: list[Event] = []
        self._closed: set[str] = set()
        self._alerts: list[pd.DataFrame] = []

    def feed(self, event: Event) -> pd.DataFrame | None:
        """Take one event. Returns the alerts of the day it closed, or None if no day closed."""
        self.stats.received += 1
        tid = event["transaction_id"]
        if tid in self._seen:
            self.stats.duplicates += 1
            return None
        day = event["event_date"]
        if day in self._closed or (self._day is not None and day < self._day):
            self.stats.late += 1
            return None
        self._seen.add(tid)

        new = None
        if self._day is not None and day > self._day:
            new = self._close_day()
        if self._day is None or day > self._day:
            self._day = day
        self._buffer.append(event)
        return new

    def finish(self) -> pd.DataFrame:
        """Close the last open day at the end of the stream."""
        return self._close_day()

    @property
    def alerts(self) -> pd.DataFrame:
        if not self._alerts:
            return _empty()
        return pd.concat(self._alerts, ignore_index=True)

    def _close_day(self) -> pd.DataFrame:
        if self._day is None:
            return _empty()
        self._closed.add(self._day)
        self.stats.days_closed += 1
        events, self._buffer = self._buffer, []
        if not events:
            return _empty()
        alerts, _ = run_rules(events_to_frame(events), self.rates)
        if not alerts.empty:
            self._alerts.append(alerts)
        return alerts


def _empty() -> pd.DataFrame:
    return pd.DataFrame(columns=ALERT_COLUMNS)
