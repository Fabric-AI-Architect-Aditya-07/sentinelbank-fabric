# ADR-003: Rules-only detection baseline in KQL, with a pandas reference

- **Status:** Accepted
- **Date:** 2026-12-07
- **Deciders:** Aditya Ahire

## Context

SentinelBank needs a first line of detection that runs on streamed transactions in the Eventhouse (ADR-001), and a **rules-only baseline** that the ML re-ranking model must beat. Without a measured baseline, the claim "ML reduces false positives" cannot be tested.

Constraints:

- Rules must be explainable to an investigator in one sentence.
- Amounts come in 15 currencies (IBM) and are compared against fixed thresholds.
- No Fabric environment is available yet, so the logic must also run and be tested locally.
- The ground-truth label (`is_suspicious`) must never be an input to a rule.

## Options considered

| Option | Pros | Cons |
|---|---|---|
| **A. Typology rules in KQL, a pandas twin for tests and the baseline** | Real-time in the Eventhouse; same logic testable in CI today; baseline measurable on the sample | Two implementations to keep in step |
| B. KQL only | One implementation | Cannot run or be tested without Fabric; no baseline until Fabric exists |
| C. Skip rules, go straight to ML | Less code | No baseline to compare against; no explainable first line; not how banks run AML |

## Decision

Use **Option A**. The catalogue is in [`docs/detection-rules.md`](../detection-rules.md), the pandas reference in [`src/sentinelbank/rules.py`](../../src/sentinelbank/rules.py) and the KQL in [`fabric/kql/`](../../fabric/kql/).

1. **Four typology rules to start:** structuring, fan-out, fan-in and pass-through (rapid in-out). Each maps to a well-known money-laundering pattern.
2. **Amounts compared in USD.** Rates come from the IBM data itself: the median implied rate of cross-currency rows where one side is USD (see `src/sentinelbank/fx.py`). The simulator uses fixed rates, so this is exact for IBM. PaySim is already labelled USD (ADR-002). ECB rates replace this when the FX pipeline exists.
3. **Daily windows.** Each rule looks at one party over one calendar day (UTC), the same as `bin(event_ts, 1d)` in KQL. Patterns that span midnight can be missed; a sliding 24-hour window is a later improvement.
4. **One alert per rule, party and day.** `alert_id` is a hash of those three values, so re-running the rules gives the same alerts.
5. **Self-transfers are ignored** (payer = payee), because moving money between your own accounts is not one of these patterns.
6. **Labels are used only to score the baseline,** never to decide whether a rule fires.

## Consequences

**Positive**
- A measured baseline (alert count, alert precision, recall of suspicious transactions) exists before any ML work.
- Every alert names its rule, so the investigator copilot can explain it in plain words.
- CI checks the rule logic on every push, without Fabric.

**Negative / risks**
- **Two implementations can drift.** Mitigation: same thresholds and names in both, listed in one catalogue; tests pin the pandas behaviour, and the KQL is checked against the baseline numbers once the Eventhouse exists.
- **Low recall is expected.** Rules catch obvious patterns only; that gap is what the ML model is for.
- **Thresholds are tuned on the sample.** Mitigation: re-check on the full HI-Small file before relying on them.
