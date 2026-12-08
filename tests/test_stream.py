"""
Unit tests for the real-time path (ADR-004): event format, replay, sinks and
the micro-batch consumer, including parity with the batch rules.

    python -m unittest discover -s tests -v
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import detect_stream  # noqa: E402
import replay_transactions  # noqa: E402
import run_rules as run_rules_script  # noqa: E402
from sentinelbank.canonical import combine, map_ibm_aml, map_paysim  # noqa: E402
from sentinelbank.events import ORDER, decode, encode, events_to_frame, to_events  # noqa: E402
from sentinelbank.replay import EventHubSink, replay  # noqa: E402
from sentinelbank.rules import run_rules  # noqa: E402
from sentinelbank.stream import MicroBatchDetector  # noqa: E402
from test_canonical import IBM_CSV, PAYSIM_CSV, read  # noqa: E402
from test_rules import RATES, ibm  # noqa: E402


def fact() -> pd.DataFrame:
    return combine(map_ibm_aml(read(IBM_CSV)), map_paysim(read(PAYSIM_CSV)))


class ListSink:
    def __init__(self):
        self.batches: list[list[str]] = []
        self.closed = False

    def send(self, lines):
        self.batches.append(list(lines))

    def close(self):
        self.closed = True


class FakeClock:
    def __init__(self):
        self.t = 0.0

    def clock(self):
        return self.t

    def sleep(self, seconds):
        self.t += seconds


class EventFormatTest(unittest.TestCase):
    def test_round_trip_is_exact_for_both_sources(self):
        f = fact()
        back = events_to_frame(decode(encode(e)) for e in to_events(f))
        pd.testing.assert_frame_equal(back, f.sort_values(ORDER, kind="stable").reset_index(drop=True))

    def test_events_are_flat_json_in_event_time_order(self):
        events = [json.loads(encode(e)) for e in to_events(fact())]
        self.assertEqual([e["event_ts"] for e in events], sorted(e["event_ts"] for e in events))
        paysim = next(e for e in events if e["source_system"] == "PAYSIM")
        self.assertIsNone(paysim["payer_bank_id"])
        self.assertEqual(paysim["schema_version"], 1)
        self.assertRegex(paysim["event_ts"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")

    def test_unknown_schema_version_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "schema_version"):
            decode('{"schema_version": 99}')


class ReplayTest(unittest.TestCase):
    def test_speed_paces_by_event_time(self):
        # Events at 00:00, 00:01 and 00:02 on day one; speed 60 => one event-minute per second.
        f = ibm((1, "A", "B", 1, "USD", 0), (1, "A", "C", 1, "USD", 0), (1, "A", "D", 1, "USD", 0))
        sink, clock = ListSink(), FakeClock()
        stats = replay(to_events(f), sink, speed=60, clock=clock.clock, sleep=clock.sleep, now=lambda: "T")
        self.assertEqual(stats.sent, 3)
        self.assertAlmostEqual(clock.t, 2.0)                 # two one-minute gaps at 60x
        self.assertEqual([len(b) for b in sink.batches], [1, 1, 1])
        self.assertTrue(sink.closed)
        self.assertEqual(json.loads(sink.batches[0][0])["emitted_at"], "T")

    def test_batches_start_and_limit(self):
        f = ibm(*[(day, "A", f"P{i}", 1, "USD", 0) for day in (1, 2) for i in range(5)])
        sink = ListSink()
        stats = replay(to_events(f), sink, batch_size=2, start="2022-09-02T00:00:00Z", limit=3)
        self.assertEqual(stats.sent, 3)
        self.assertEqual([len(b) for b in sink.batches], [2, 1])
        self.assertTrue(all(json.loads(l)["event_date"] == "2022-09-02" for b in sink.batches for l in b))

    def test_eventhub_sink_starts_a_new_batch_when_full(self):
        class Batch(list):
            def add(self, item):
                if len(self) == 2:
                    raise ValueError("full")
                self.append(item)

        class Producer:
            sent, closed = [], False
            def create_batch(self): return Batch()
            def send_batch(self, batch): self.sent.append(list(batch))
            def close(self): Producer.closed = True

        producer = Producer()
        sink = EventHubSink(producer=producer)
        sink.send(["a", "b", "c", "d", "e"])
        sink.close()
        self.assertEqual(len(producer.sent), 3)
        self.assertEqual([len(b) for b in producer.sent], [2, 2, 1])
        self.assertTrue(Producer.closed)


class MicroBatchDetectorTest(unittest.TestCase):
    def test_matches_batch_rules_and_drops_repeats(self):
        f = ibm(
            *[(1, "HUB", f"P{i}", 50, "USD", 0) for i in range(5)],     # FAN_OUT day 1
            *[(2, "S", f"Q{i}", 9000, "USD", 0) for i in range(3)],     # STRUCTURING day 2
        )
        events = list(to_events(f))
        detector = MicroBatchDetector(RATES)
        closed_by = [detector.feed(e) for e in events + events[:2]]   # last two are repeats
        detector.finish()
        batch, _ = run_rules(f, RATES)
        self.assertEqual(detector.stats.duplicates, 2)
        self.assertEqual(detector.stats.days_closed, 2)
        self.assertEqual(sorted(detector.alerts["alert_id"]), sorted(batch["alert_id"]))
        self.assertEqual(sum(a is not None for a in closed_by), 1)   # day 1 closes when day 2 starts

    def test_events_for_a_closed_day_are_late(self):
        day1, day2 = list(to_events(ibm((1, "A", "B", 1, "USD", 0)))), list(to_events(ibm((2, "C", "D", 1, "USD", 0))))
        detector = MicroBatchDetector(RATES)
        detector.feed(day2[0])
        detector.feed(day1[0])                                         # older than the open day
        self.assertEqual(detector.stats.late, 1)

    def test_sample_stream_equals_batch_end_to_end(self):
        with tempfile.TemporaryDirectory() as tmp, redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            stream_file = str(Path(tmp, "events.jsonl"))
            replay_transactions.main(["--out", stream_file])
            run_rules_script.main(["--out", tmp])
            detector = detect_stream.main([
                "--in", stream_file, "--rates", str(Path(tmp, "fx_rates.csv")),
                "--out", str(Path(tmp, "stream_alerts.csv.gz")),
                "--check-against", str(Path(tmp, "alerts.csv.gz")),
            ])
        self.assertEqual(len(detector.alerts), 1_440)
        self.assertEqual(detector.stats.received, 176_402)


if __name__ == "__main__":
    unittest.main()
