# Data dictionary: `silver.fact_transaction`

One row per money movement from either source, in one shape. Design and trade-offs: [ADR-002](../adr/ADR-002-canonical-transaction-model.md). Reference implementation: [`src/sentinelbank/canonical.py`](../../src/sentinelbank/canonical.py).

- **Grain:** one source transaction row
- **Key:** `transaction_id` (unique, deterministic)
- **Storage:** Delta table in the Silver Lakehouse
- **Types:** Delta/Spark SQL types. The pandas reference implementation uses the nearest pandas type (`string`, `Int64`, `float64`, `boolean`, `datetime64`).

## Columns

| # | Column | Type | Null? | IBM AML source | PaySim source | Notes |
|---|---|---|---|---|---|---|
| 1 | `transaction_id` | STRING | No | Derived | Derived | `IBM-` / `PS-` + 20 hex chars of SHA-1 over the source fields and an occurrence number |
| 2 | `source_system` | STRING | No | `'IBM_AML'` | `'PAYSIM'` | |
| 3 | `source_row_number` | BIGINT | No | Row position in file | Row position in file | 1-based, header excluded. Lineage only, not part of the ID |
| 4 | `channel` | STRING | No | `'CORE_BANKING'` | `'MOBILE_WALLET'` | |
| 5 | `event_ts` | TIMESTAMP | No | `Timestamp` | `step` | IBM treated as UTC. PaySim: anchor + (`step` − 1) hours |
| 6 | `event_date` | DATE | No | Date of `event_ts` | Date of `event_ts` | Partition column |
| 7 | `txn_type` | STRING | No | `Payment Format`, mapped | `type` | See [transaction types](#transaction-types) |
| 8 | `source_txn_type` | STRING | No | `Payment Format` | `type` | Raw value, unchanged |
| 9 | `payer_party_key` | STRING | No | `IBM:<From Bank>:<Account>` | `PAYSIM:<nameOrig>` | Bank ID as integer |
| 10 | `payer_bank_id` | INT | IBM only | `From Bank` as integer | null | Joins to `core.bank.bank_id` |
| 11 | `payer_account_id` | STRING | No | First `Account` | `nameOrig` | |
| 12 | `payee_party_key` | STRING | No | `IBM:<To Bank>:<Account>` | `PAYSIM:<nameDest>` | |
| 13 | `payee_bank_id` | INT | IBM only | `To Bank` as integer | null | |
| 14 | `payee_account_id` | STRING | No | Second `Account` | `nameDest` | |
| 15 | `payee_party_type` | STRING | No | `'ACCOUNT'` | `'MERCHANT'` if `nameDest` starts with `M`, else `'CUSTOMER'` | |
| 16 | `amount_sent` | DECIMAL(24,8) | No | `Amount Paid` | `amount` | In `currency_sent` |
| 17 | `currency_sent` | STRING(3) | No | `Payment Currency`, ISO code | `'USD'` (assumed) | See [currencies](#currencies) |
| 18 | `amount_received` | DECIMAL(24,8) | No | `Amount Received` | `amount` | In `currency_received` |
| 19 | `currency_received` | STRING(3) | No | `Receiving Currency`, ISO code | `'USD'` (assumed) | |
| 20 | `payer_balance_before` | DECIMAL(24,8) | PaySim only | null | `oldbalanceOrg` | |
| 21 | `payer_balance_after` | DECIMAL(24,8) | PaySim only | null | `newbalanceOrig` | |
| 22 | `payee_balance_before` | DECIMAL(24,8) | PaySim customers only | null | `oldbalanceDest` | Null for merchants (always 0 in source) |
| 23 | `payee_balance_after` | DECIMAL(24,8) | PaySim customers only | null | `newbalanceDest` | Null for merchants |
| 24 | `is_suspicious` | BOOLEAN | No | `Is Laundering` = 1 | `isFraud` = 1 | Ground-truth label. Never a model feature |
| 25 | `is_flagged_by_source` | BOOLEAN | PaySim only | null | `isFlaggedFraud` = 1 | The source system's own rule output, not ground truth |

## Transaction types

| `txn_type` | IBM `Payment Format` | PaySim `type` |
|---|---|---|
| `ACH` | ACH | |
| `CHEQUE` | Cheque | |
| `CARD` | Credit Card | |
| `CASH` | Cash | |
| `WIRE` | Wire | |
| `CRYPTO` | Bitcoin | |
| `REINVESTMENT` | Reinvestment | |
| `CASH_IN` | | CASH_IN |
| `CASH_OUT` | | CASH_OUT |
| `DEBIT` | | DEBIT |
| `PAYMENT` | | PAYMENT |
| `TRANSFER` | | TRANSFER |

An unknown value stops the load.

## Currencies

| IBM name | Code | | IBM name | Code |
|---|---|---|---|---|
| US Dollar | USD | | Yen | JPY |
| Euro | EUR | | Ruble | RUB |
| UK Pound | GBP | | Rupee | INR |
| Swiss Franc | CHF | | Yuan | CNY |
| Canadian Dollar | CAD | | Shekel | ILS |
| Australian Dollar | AUD | | Saudi Riyal | SAR |
| Mexican Peso | MXN | | Brazil Real | BRL |
| Bitcoin | XBT | | | |

`XBT` is not an ISO 4217 code (Bitcoin has none) but is the common market code. An unknown currency name stops the load.

## Assumptions

1. **IBM timestamps are UTC.** The file gives no time zone.
2. **PaySim starts on 2022-09-01 00:00 UTC.** `step` 1 is that hour. This lines PaySim up with IBM HI-Small (September 2022). PaySim has hourly resolution only, so its minutes are always `00`.
3. **PaySim amounts are in USD.** PaySim does not name a currency. This is a labelling choice so both sources go through the same FX step.
4. **Amounts keep full source precision.** Columns are DECIMAL(24,8) because IBM Bitcoin amounts carry up to 6 decimals (e.g. `0.016891`). Nothing is rounded in Silver.
5. **Self-transfers are kept.** IBM has many rows where payer and payee are the same account (e.g. `Reinvestment`). They are valid rows; rules can filter on `payer_party_key = payee_party_key`.
