"""
Run the detection rules on a replayed event stream, day by day (ADR-004), and
optionally check the alerts equal the batch alerts from run_rules.py.

Usage (PowerShell):
    python scripts/replay_transactions.py          # writes data/stream/transactions.jsonl
    python scripts/run_rules.py                    # writes data/alerts/ (batch alerts + fx_rates.csv)
    python scripts/detect_stream.py --check-against data/alerts/alerts.csv.gz
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from sentinelbank.events import decode  # noqa: E402
from sentinelbank.stream import MicroBatchDetector  # noqa: E402

DEFAULT_IN = "data/stream/transactions.jsonl"
DEFAULT_RATES = "data/alerts/fx_rates.csv"
DEFAULT_OUT = "data/alerts/stream_alerts.csv.gz"


def compare(stream: pd.DataFrame, batch: pd.DataFrame) -> list[str]:
    """Differences between two alert sets, by alert_id, count and linked transactions."""
    cols = ["alert_id", "txn_count", "transaction_ids"]
    s = stream[cols].astype(str).set_index("alert_id")
    b = batch[cols].astype(str).set_index("alert_id")
    problems = []
    if only := sorted(set(s.index) - set(b.index)):
        problems.append(f"{len(only)} alerts only in the stream, e.g. {only[:3]}")
    if only := sorted(set(b.index) - set(s.index)):
        problems.append(f"{len(only)} alerts only in the batch, e.g. {only[:3]}")
    common = sorted(set(s.index) & set(b.index))
    changed = [a for a in common if not s.loc[a].equals(b.loc[a])]
    if changed:
        problems.append(f"{len(changed)} alerts differ, e.g. {changed[:3]}")
    return problems


def main(argv: list[str] | None = None) -> MicroBatchDetector:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--in", dest="inp", default=DEFAULT_IN, help="JSON Lines event file")
    parser.add_argument("--rates", default=DEFAULT_RATES, help="CSV of currency_code, rate_to_usd")
    parser.add_argument("--out", default=DEFAULT_OUT)
    parser.add_argument("--check-against", default=None, help="Batch alerts CSV; exit 1 if the stream differs")
    args = parser.parse_args(argv)

    rates_df = pd.read_csv(args.rates)
    detector = MicroBatchDetector(dict(zip(rates_df["currency_code"], rates_df["rate_to_usd"].astype(float))))
    with open(args.inp, encoding="utf-8") as f:
        for line in f:
            if line.strip():
                detector.feed(decode(line))
    detector.finish()

    alerts = detector.alerts
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    alerts.to_csv(args.out, index=False, date_format="%Y-%m-%d")
    st = detector.stats
    print(f"Events: {st.received:,} received, {st.duplicates:,} duplicates, {st.late:,} late; "
          f"{st.days_closed} days closed; {len(alerts):,} alerts -> {args.out}")

    if args.check_against:
        problems = compare(alerts, pd.read_csv(args.check_against))
        if problems:
            print("Stream alerts differ from batch alerts:\n  " + "\n  ".join(problems))
            raise SystemExit(1)
        print("Stream alerts match batch alerts.")
    return detector


if __name__ == "__main__":
    main()
