# Detection rule catalogue

Rules-only baseline for SentinelBank. Design: [ADR-003](adr/ADR-003-detection-rules.md). Reference implementation: [`src/sentinelbank/rules.py`](../src/sentinelbank/rules.py). Real-time version: [`fabric/kql/`](../fabric/kql/).

All rules:

- run on `silver.fact_transaction`, one party over one calendar day (UTC)
- compare amounts in USD (`amount_usd` = `amount_sent` × rate to USD)
- ignore self-transfers (payer = payee)
- raise at most one alert per rule, party and day

| Rule ID | Typology | Fires when | Party | Transactions linked to the alert |
|---|---|---|---|---|
| `STRUCTURING` | Splitting cash to stay under a reporting threshold | 3 or more payments of **8,000–9,999.99 USD** by one payer in a day | Payer | The payments in that band |
| `FAN_OUT` | Spreading funds across many accounts | One payer pays **5 or more distinct payees** in a day | Payer | All of that payer's payments that day |
| `FAN_IN` | Collecting funds from many accounts | One payee is paid by **5 or more distinct payers** in a day | Payee | All payments to that payee that day |
| `PASS_THROUGH` | Money mule / rapid in-out | A party receives **10,000 USD or more** and sends out **80–120%** of it the same day | Party | Its incoming and outgoing payments that day |

## Alert record

| Column | Meaning |
|---|---|
| `alert_id` | `ALR-` + 20 hex chars of SHA-1 over rule, party and day |
| `rule_id` | One of the IDs above |
| `party_key` | The payer, payee or party named in the table |
| `alert_date` | The day the pattern happened |
| `txn_count` | Transactions linked to the alert |
| `total_amount_usd` | Sum of their `amount_usd` |
| `transaction_ids` | The linked `transaction_id` values, separated by `;` |

## Baseline metrics

`python scripts/run_rules.py` scores the rules against the ground-truth label:

- **Alerts:** number of alerts raised
- **Alert precision:** share of alerts that include at least one suspicious transaction
- **Suspicious recall:** share of suspicious transactions linked to at least one alert

These are the numbers the ML re-ranking model must beat.

### Baseline on the IBM AML sample (176,402 transactions, 168 suspicious)

| Rule | Alerts | Alert precision | Suspicious caught | Recall |
|---|---:|---:|---:|---:|
| `STRUCTURING` | 28 | 3.6% | 1 | 0.6% |
| `FAN_OUT` | 1,158 | 0.9% | 11 | 6.5% |
| `FAN_IN` | 137 | 7.3% | 16 | 9.5% |
| `PASS_THROUGH` | 117 | 2.6% | 6 | 3.6% |
| **All rules** | **1,440** | **1.7%** | **33** | **19.6%** |

About 98 of every 100 alerts are false positives and four in five suspicious transactions are missed: the gap the ML model is for. Pinned in `tests/test_rules.py`, so a rule change that moves these numbers fails CI until the table is updated.

## ML re-ranking

The rules decide which alerts exist; a model decides the order they are worked in. Design: [ADR-005](adr/ADR-005-ml-alert-reranking.md). Code: [`features.py`](../src/sentinelbank/features.py), [`rerank.py`](../src/sentinelbank/rerank.py), [`scripts/rerank_alerts.py`](../scripts/rerank_alerts.py).

- A logistic regression scores every transaction from features known by the end of its day.
- An alert's `ml_score` is its highest linked transaction score; `ml_top_transaction_id` names that transaction.
- Trained on 1–6 Sep 2022, compared only on alerts raised after 6 Sep (567 alerts, 16 with a suspicious transaction).

### Held-out results on the IBM AML sample

| Queue sorted by | Average precision | Precision in top 25 | Precision in top 50 | Recall in top 100 |
|---|---:|---:|---:|---:|
| **ML score** | **0.39** | **24%** | **22%** | **81%** (13 of 16) |
| Rules only: total amount | 0.19 | 20% | 10% | 31% (5 of 16) |
| Rules only: transaction count | 0.18 | 12% | 8% | 25% (4 of 16) |
| Random order (expected) | 0.03 | 3% | 3% | 18% |

Working the first 100 alerts of the ML queue finds 13 of the 16 suspicious alerts, against 5 when sorted by amount. Only 16 positives are held out, so treat this as a sanity check rather than a performance claim. CI runs `python scripts/rerank_alerts.py --check`, which fails if the model stops beating both rules-only queues; the numbers are pinned in `tests/test_rerank.py`.

The strongest pulls (standardised coefficients, `data/alerts/coefficients.csv`): many distinct payees for the payer that day (up), many payments by the payer that day without new payees (down), and ACH payments (up). Scores rank alerts; they are not probabilities and must not be shown as a chance of laundering.
