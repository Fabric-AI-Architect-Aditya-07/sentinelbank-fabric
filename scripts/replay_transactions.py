"""
Replay transactions as a real-time stream (ADR-004).

Builds Silver in memory from the source files (same steps and data quality
checks as build_silver.py), then sends one JSON event per transaction in
event-time order.

Sinks:
    file      JSON Lines file (default: data/stream/transactions.jsonl, git-ignored)
    stdout    one JSON line per event, for piping
    eventhub  Fabric Eventstream custom endpoint (Event Hubs protocol).
              Needs `pip install azure-eventhub` and the connection string in
              the SENTINELBANK_EVENTHUB_CONNECTION environment variable.

Usage (PowerShell):
    python scripts/replay_transactions.py                          # whole sample to a file, as fast as possible
    python scripts/replay_transactions.py --speed 3600 --limit 5000 --sink stdout
    $env:SENTINELBANK_EVENTHUB_CONNECTION = "<from the Eventstream custom endpoint>"
    python scripts/replay_transactions.py --sink eventhub --speed 3600
    python scripts/replay_transactions.py --sink eventhub --start 2022-09-05T00:00:00Z   # resume
"""

from __future__ import annotations

import argparse
import os
import sys
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from build_silver import DEFAULT_IBM, build_silver  # noqa: E402
from sentinelbank.events import to_events  # noqa: E402
from sentinelbank.replay import DEFAULT_BATCH_SIZE, EventHubSink, FileSink, ReplayStats, StdoutSink, replay  # noqa: E402

DEFAULT_OUT = "data/stream/transactions.jsonl"
CONNECTION_ENV = "SENTINELBANK_EVENTHUB_CONNECTION"


def make_sink(kind: str, out: str, eventhub_name: str | None):
    if kind == "file":
        return FileSink(out)
    if kind == "stdout":
        return StdoutSink()
    connection = os.environ.get(CONNECTION_ENV)
    if not connection:
        raise SystemExit(f"Set {CONNECTION_ENV} to the Eventstream custom endpoint connection string")
    return EventHubSink(connection, eventhub_name=eventhub_name)


def main(argv: list[str] | None = None) -> ReplayStats:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--ibm", default=DEFAULT_IBM, help="IBM AML transactions CSV ('' to skip)")
    parser.add_argument("--paysim", default=None, help="PaySim CSV (optional)")
    parser.add_argument("--sink", choices=["file", "stdout", "eventhub"], default="file")
    parser.add_argument("--out", default=DEFAULT_OUT, help="Output file for --sink file")
    parser.add_argument("--speed", type=float, default=0.0, help="Event-time seconds per wall-clock second; 0 = no waiting")
    parser.add_argument("--batch-size", type=int, default=DEFAULT_BATCH_SIZE)
    parser.add_argument("--start", default=None, help="Skip events before this UTC time, e.g. 2022-09-05T00:00:00Z")
    parser.add_argument("--limit", type=int, default=None, help="Stop after this many events")
    parser.add_argument("--eventhub-name", default=None, help="Only if the connection string has no EntityPath")
    args = parser.parse_args(argv)

    # Progress goes to stderr so --sink stdout carries events only.
    with redirect_stdout(sys.stderr):
        fact, _ = build_silver(args.ibm or None, args.paysim)

    sink = make_sink(args.sink, args.out, args.eventhub_name)
    stats = replay(to_events(fact), sink, speed=args.speed, batch_size=args.batch_size, start=args.start, limit=args.limit)

    target = args.out if args.sink == "file" else args.sink
    print(
        f"Replayed {stats.sent:,} events in {stats.batches:,} batches to {target} "
        f"({stats.first_event_ts} to {stats.last_event_ts}, {stats.wall_seconds:.1f}s)",
        file=sys.stderr,
    )
    return stats


if __name__ == "__main__":
    main()
