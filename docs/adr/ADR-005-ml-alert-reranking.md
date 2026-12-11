# ADR-005: ML re-ranking of rule alerts

- **Status:** Accepted
- **Date:** 2026-12-09
- **Deciders:** Aditya Ahire

## Context

The rules-only baseline (ADR-003) raises 1,440 alerts on the IBM AML sample, and only 25 of them (1.7%) include a suspicious transaction. An investigator works the queue from the top, so the order of the queue matters as much as which alerts exist. Today the natural order is by amount, which puts large but ordinary activity first.

The data limits what is sensible:

- **Few positives.** 168 suspicious transactions and 25 suspicious alerts in the sample. An alert-level model would learn from about a dozen examples.
- **No leakage.** Rules run at the end of each day, so a score may use that day's activity and earlier, never later days, and never the label.
- **Runs locally and in CI** with no Fabric or Azure, like the rest of the pipeline, and with no new heavy dependency.
- **Explainable.** Investigators and, later, the copilot need to say why an alert is high in the queue.

## Options considered

| Option | Pros | Cons |
|---|---|---|
| **A. Re-rank rule alerts with a transaction-level logistic regression (numpy); alert score = highest linked transaction score** | Learns from all 168 suspicious transactions; coefficients explain each score; deterministic; no new dependency | Linear model; can miss feature interactions |
| B. Gradient-boosted trees (LightGBM / scikit-learn) on transactions | Usually stronger on tabular data | New dependency; harder to explain; overfits easily on 168 positives |
| C. Alert-level classifier | Scores exactly what is reviewed | About a dozen positive examples to learn from |
| D. Replace the rules with a model that raises its own alerts | Could catch what the rules miss | Loses the typology reason on each alert; much harder to defend to a regulator |

## Decision

Use **Option A**. The rules still decide *which* alerts exist; the model only decides *their order*.

1. **Features** ([`src/sentinelbank/features.py`](../../src/sentinelbank/features.py)): amount in USD, payment type, cross-bank, cross-currency, round amount, first payment between the pair, and the payer's and payee's activity that day (transactions, distinct counterparties, USD totals, whether the payee also pays out). All are known by the end of the day.
2. **Model** ([`src/sentinelbank/rerank.py`](../../src/sentinelbank/rerank.py)): logistic regression on standardised features, L2 penalty 1.0, classes weighted equally, fitted by Newton's method. Saved as JSON (features, scaling, coefficients), so any engine can score it, including a Fabric notebook.
3. **Alert score:** the highest score among the alert's linked transactions. The transaction behind it is stored as `ml_top_transaction_id`, so the investigator starts from it.
4. **Time split:** train on days up to `--train-until` (default 2022-09-06), compare only on alerts raised after it. The penalty is the default, 1.0. Values from 0.1 to 100 were tried on these held-out days while prototyping (average precision 0.38 to 0.45, best at 100); 1.0 was kept, but the held-out days were seen before the choice, so they are not a fully blind test.
5. **What it must beat:** the same held-out alerts sorted by total amount and by transaction count. Main measure: average precision; also precision and recall in the top 25, 50 and 100.
6. **CI gate:** `python scripts/rerank_alerts.py --check` fails the build if the model's average precision is not above both rules-only queues.

## Consequences

**Positive**
- On the sample's held-out days the model roughly doubles average precision over the amount-sorted queue (see [detection-rules.md](../detection-rules.md#ml-re-ranking)).
- Every alert keeps its rule and typology; the score is an extra column, not a replacement.
- Coefficients give a ready explanation for each score.

**Negative / risks**
- **Small held-out set** (16 suspicious alerts). Results will move with the cutoff day and are a sanity check, not a performance claim. The full IBM dataset is the real test.
- **Scores are for ranking only.** Class weighting means they are not calibrated probabilities and must not be shown as "chance of laundering".
- **Same-day features** mean an alert's score is final only when its day closes, which is also when the daily rules fire.
- **Synthetic labels.** IBM AML suspicious flags come from a simulator; a model that ranks them well has learned the simulator's patterns, not necessarily real ones.

## Fabric mapping

Training runs in a Fabric notebook on `silver.fact_transaction`, tracked as an MLflow experiment and registered as a Fabric ML model. A scheduled notebook scores each day's alerts and writes `ml_score` and `ml_top_transaction_id` next to the alert in the Gold layer, where the triage report sorts by them.
