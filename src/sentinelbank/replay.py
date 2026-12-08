"""
Replay transaction events as a stream (ADR-004).

Events are sent in event-time order. With speed > 0, the wall-clock gap
between two events is their event-time gap divided by speed (speed=3600 sends
one hour of data per second). With speed = 0 they are sent as fast as possible.

    stats = replay(to_events(fact), FileSink("data/stream/transactions.jsonl"), speed=3600)

Sinks: FileSink (JSON Lines), StdoutSink, EventHubSink (Fabric Eventstream
custom endpoint; needs `pip install azure-eventhub`).
"""

from __future__ import annotations

import sys
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Protocol, TextIO

from sentinelbank.events import TS_FORMAT, Event, encode

DEFAULT_BATCH_SIZE = 500


class Sink(Protocol):
    def send(self, lines: list[str]) -> None: ...
    def close(self) -> None: ...


class FileSink:
    """Append events to a JSON Lines file."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._f: TextIO = open(self.path, "w", encoding="utf-8", newline="\n")

    def send(self, lines: list[str]) -> None:
        self._f.write("".join(line + "\n" for line in lines))
        self._f.flush()

    def close(self) -> None:
        self._f.close()


class StdoutSink:
    def send(self, lines: list[str]) -> None:
        sys.stdout.write("".join(line + "\n" for line in lines))

    def close(self) -> None:
        sys.stdout.flush()


class EventHubSink:
    """
    Send events to an Event Hubs-compatible endpoint, such as a Fabric
    Eventstream custom endpoint. Pass a connection string (read it from an
    environment variable, never hard-code it) or a ready producer client.
    """

    def __init__(self, connection_string: str | None = None, eventhub_name: str | None = None, producer: Any = None):
        if producer is None:
            if not connection_string:
                raise ValueError("EventHubSink needs a connection string or a producer")
            try:
                from azure.eventhub import EventHubProducerClient
            except ImportError as exc:  # optional dependency
                raise RuntimeError("The eventhub sink needs: pip install azure-eventhub") from exc
            producer = EventHubProducerClient.from_connection_string(connection_string, eventhub_name=eventhub_name)
        self.producer = producer

    def send(self, lines: list[str]) -> None:
        from_text = _event_data_factory()
        batch = self.producer.create_batch()
        for line in lines:
            try:
                batch.add(from_text(line))
            except ValueError:  # batch is full: send it and start a new one
                self.producer.send_batch(batch)
                batch = self.producer.create_batch()
                batch.add(from_text(line))
        if len(batch):
            self.producer.send_batch(batch)

    def close(self) -> None:
        self.producer.close()


def _event_data_factory() -> Callable[[str], Any]:
    try:
        from azure.eventhub import EventData
        return EventData
    except ImportError:  # stand-in producers in tests accept plain strings
        return lambda line: line


@dataclass
class ReplayStats:
    sent: int = 0
    batches: int = 0
    first_event_ts: str | None = None
    last_event_ts: str | None = None
    wall_seconds: float = 0.0


def _parse_ts(value: str) -> datetime:
    return datetime.strptime(value, TS_FORMAT).replace(tzinfo=timezone.utc)


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime(TS_FORMAT)


def replay(
    events: Iterable[Event],
    sink: Sink,
    speed: float = 0.0,
    batch_size: int = DEFAULT_BATCH_SIZE,
    start: str | None = None,
    limit: int | None = None,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
    now: Callable[[], str] = _utc_now,
) -> ReplayStats:
    """
    Send events to sink in batches, paced by event time.

    start  skip events before this event_ts ("2022-09-05T00:00:00Z"), to resume a replay
    limit  stop after this many events
    """
    if speed < 0 or batch_size < 1:
        raise ValueError("speed must be >= 0 and batch_size >= 1")
    start_ts = _parse_ts(start) if start else None
    stats = ReplayStats()
    wall_start = clock()
    first: datetime | None = None
    pending: list[Event] = []

    def flush() -> None:
        if not pending:
            return
        emitted_at = now()
        sink.send([encode({**e, "emitted_at": emitted_at}) for e in pending])
        stats.sent += len(pending)
        stats.batches += 1
        stats.last_event_ts = pending[-1]["event_ts"]
        pending.clear()

    try:
        for event in events:
            if limit is not None and stats.sent + len(pending) >= limit:
                break
            ts = _parse_ts(event["event_ts"])
            if start_ts and ts < start_ts:
                continue
            if first is None:
                first = ts
                stats.first_event_ts = event["event_ts"]
            if speed > 0:
                due = wall_start + (ts - first).total_seconds() / speed
                wait = due - clock()
                if wait > 0:
                    flush()  # send what is due before waiting
                    sleep(wait)
            pending.append(event)
            if len(pending) >= batch_size:
                flush()
        flush()
    finally:
        sink.close()
        stats.wall_seconds = clock() - wall_start
    return stats
