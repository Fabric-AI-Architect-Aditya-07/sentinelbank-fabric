"""
Unit tests for USD rates, the detection rules and the rules-only baseline.

    python -m unittest discover -s tests -v
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import run_rules as run_rules_script  # noqa: E402
from sentinelbank.canonical import map_ibm_aml  # noqa: E402
from sentinelbank.fx import implied_usd_rates  # noqa: E402
from sentinelbank.rules import evaluate, run_rules  # noqa: E402

HEADER = ("Timestamp,From Bank,Account,To Bank,Account,Amount Received,Receiving Currency,"
          "Amount Paid,Payment Currency,Payment Format,Is Laundering\n")
RATES = {"USD": 1.0, "EUR": 1.2}


def ibm(*rows: tuple) -> pd.DataFrame:
    """rows: (day, payer, payee, amount, currency, label). Payer/payee are account IDs at bank 1."""
    lines = []
    for i, (day, payer, payee, amount, currency, label) in enumerate(rows):
        name = {"USD": "US Dollar", "EUR": "Euro"}[currency]
        ts = f"2022/09/{day:02d} {i // 60:02d}:{i % 60:02d}"
        lines.append(f"{ts},001,{payer},001,{payee},{amount},{name},{amount},{name},ACH,{label}")
    return map_ibm_aml(pd.read_csv(StringIO(HEADER + "\n".join(lines) + "\n"), dtype=str))


def fired(fact: pd.DataFrame) -> list[tuple[str, str]]:
    alerts, _ = run_rules(fact, RATES)
    return sorted(zip(alerts["rule_id"], alerts["party_key"]))


class FxTest(unittest.TestCase):
    def test_rates_are_implied_from_usd_rows(self):
        text = HEADER + (
            "2022/09/01 00:00,001,A,001,B,100.00,Euro,117.00,US Dollar,Wire,0\n"   # paid USD, received EUR
            "2022/09/01 00:01,001,B,001,C,234.00,US Dollar,200.00,Euro,Wire,0\n"   # paid EUR, received USD
        )
        rates = implied_usd_rates(map_ibm_aml(pd.read_csv(StringIO(text), dtype=str)))
        self.assertEqual(rates["USD"], 1.0)
        self.assertAlmostEqual(rates["EUR"], 1.17)

    def test_currency_without_a_usd_pair_is_an_error(self):
        with self.assertRaisesRegex(ValueError, "EUR"):
            implied_usd_rates(ibm((1, "A", "B", 10, "EUR", 0)))


class RulesTest(unittest.TestCase):
    def test_structuring_needs_three_payments_in_the_band(self):
        three = ibm(*[(1, "S", f"P{i}", 9000, "USD", 0) for i in range(3)])
        two = ibm(*[(1, "S", f"P{i}", 9000, "USD", 0) for i in range(2)])
        at_limit = ibm(*[(1, "S", f"P{i}", 10000, "USD", 0) for i in range(3)])
        in_eur = ibm(*[(1, "S", f"P{i}", 7000, "EUR", 0) for i in range(3)])   # 8,400 USD
        self.assertEqual(fired(three), [("STRUCTURING", "IBM:1:S")])
        self.assertEqual(fired(two), [])
        self.assertEqual(fired(at_limit), [])
        self.assertEqual(fired(in_eur), [("STRUCTURING", "IBM:1:S")])

    def test_fan_out_and_fan_in_need_five_distinct_parties(self):
        out5 = ibm(*[(1, "HUB", f"P{i}", 50, "USD", 0) for i in range(5)])
        out4 = ibm(*[(1, "HUB", f"P{i % 4}", 50, "USD", 0) for i in range(5)])  # 5 payments, 4 payees
        in5 = ibm(*[(1, f"P{i}", "HUB", 50, "USD", 0) for i in range(5)])
        self.assertEqual(fired(out5), [("FAN_OUT", "IBM:1:HUB")])
        self.assertEqual(fired(out4), [])
        self.assertEqual(fired(in5), [("FAN_IN", "IBM:1:HUB")])

    def test_pass_through_needs_matching_out_flow_same_day(self):
        mule = ibm((1, "X", "M", 20000, "USD", 0), (1, "M", "Y", 19000, "USD", 0))
        too_little = ibm((1, "X", "M", 20000, "USD", 0), (1, "M", "Y", 10000, "USD", 0))
        next_day = ibm((1, "X", "M", 20000, "USD", 0), (2, "M", "Y", 19000, "USD", 0))
        self.assertEqual(fired(mule), [("PASS_THROUGH", "IBM:1:M")])
        self.assertEqual(fired(too_little), [])
        self.assertEqual(fired(next_day), [])

    def test_self_transfers_are_ignored(self):
        self.assertEqual(fired(ibm(*[(1, "S", "S", 9000, "USD", 0) for _ in range(5)])), [])

    def test_one_stable_alert_per_rule_party_and_day(self):
        fact = ibm(*[(day, "HUB", f"P{i}", 50, "USD", 0) for day in (1, 2) for i in range(6)])
        first, _ = run_rules(fact, RATES)
        again, _ = run_rules(fact.iloc[::-1], RATES)
        self.assertEqual(len(first), 2)
        self.assertEqual(first["txn_count"].tolist(), [6, 6])
        self.assertTrue(first["alert_id"].str.fullmatch(r"ALR-[0-9a-f]{20}").all())
        self.assertEqual(first["alert_id"].tolist(), again["alert_id"].tolist())

    def test_evaluate_scores_alerts_against_the_label(self):
        fact = ibm(
            *[(1, "HUB", f"P{i}", 50, "USD", int(i == 0)) for i in range(5)],   # FAN_OUT, 1 suspicious
            *[(1, "S", f"Q{i}", 9000, "USD", 0) for i in range(3)],             # STRUCTURING, clean
            (2, "Z", "W", 10, "USD", 1),                                        # suspicious, not caught
        )
        _, links = run_rules(fact, RATES)
        m = evaluate(links, fact)
        self.assertEqual((m["alerts"], m["alerts_with_suspicious"]), (2, 1))
        self.assertEqual((m["suspicious_caught"], m["suspicious_total"]), (1, 2))
        self.assertAlmostEqual(m["alert_precision"], 0.5)
        self.assertAlmostEqual(m["suspicious_recall"], 0.5)


class BaselineTest(unittest.TestCase):
    def test_sample_baseline_is_pinned(self):
        with tempfile.TemporaryDirectory() as tmp, redirect_stdout(StringIO()):
            metrics = run_rules_script.main(["--out", tmp]).set_index("rule_id")
            self.assertTrue(Path(tmp, "alerts.csv.gz").exists())
            self.assertEqual(len(pd.read_csv(Path(tmp, "fx_rates.csv"))), 15)
        self.assertEqual(metrics.loc["ALL", "alerts"], 1_440)
        self.assertEqual(metrics.loc["ALL", "suspicious_caught"], 33)
        self.assertEqual(metrics.loc["ALL", "suspicious_total"], 168)
        self.assertEqual(
            metrics.loc[["STRUCTURING", "FAN_OUT", "FAN_IN", "PASS_THROUGH"], "alerts"].tolist(),
            [28, 1_158, 137, 117],
        )


if __name__ == "__main__":
    unittest.main()
