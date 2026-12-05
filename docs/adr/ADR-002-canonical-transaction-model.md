# ADR-002: One canonical transaction model for IBM AML and PaySim

- **Status:** Accepted
- **Date:** 2026-12-05
- **Deciders:** Aditya Ahire

## Context

SentinelBank has two transaction sources with different shapes:

| | IBM AML (core banking) | PaySim (mobile wallet) |
|---|---|---|
| Time | Wall-clock timestamp (`2022/09/01 00:25`) | `step` = hours since simulation start |
| Parties | Bank ID + account number on both sides | Customer (`C…`) or merchant (`M…`) wallet IDs |
| Amounts | Amount paid and received, each with its own currency name | One amount, no currency |
| Balances | Not provided | Before/after balances for both sides |
| Label | `Is Laundering` | `isFraud`, plus a rule flag `isFlaggedFraud` |
| Transaction ID | None | None |

Detection rules, the ML model, the Power BI report and the investigator copilot all need to treat a transaction the same way regardless of where it came from. That is the "two systems, no single view of risk" problem in the README.

## Options considered

| Option | Pros | Cons |
|---|---|---|
| **A. One canonical `silver.fact_transaction` table, both sources mapped into it** | One table for rules, features, reports and the copilot; source differences resolved once, in one place | Some columns are always null for one source; mapping rules must be agreed and documented |
| B. Keep two Silver tables and union them in Gold | Each Silver table mirrors its source closely | Every consumer has to repeat the union and know both schemas; rules duplicated |
| C. Separate pipelines and reports per source | Simplest to build | No single view of risk, which is the problem the project exists to solve |

## Decision

Use **Option A**. Both sources map to `silver.fact_transaction` (25 columns, see the [data dictionary](../data-dictionary/fact_transaction.md)). The reference implementation is [`src/sentinelbank/canonical.py`](../../src/sentinelbank/canonical.py); the Fabric notebooks apply the same rules in PySpark.

### Mapping rules

1. **Deterministic transaction IDs.** Neither source has an ID, so `transaction_id` = source prefix (`IBM-` / `PS-`) + the first 20 hex characters of a SHA-1 over the source fields. Identical rows get an occurrence number in the hash, so IDs stay unique and do not change when the file is re-read or re-ordered.
2. **One direction: payer → payee.** IBM `From`/`To` and PaySim `nameOrig`/`nameDest` become `payer_*` and `payee_*`.
3. **Namespaced party keys.** `payer_party_key` / `payee_party_key` are `IBM:<bank_id>:<account>` or `PAYSIM:<wallet_id>`. Bank IDs are stored as integers (`"010"` → `10`), matching `core.account` in Azure SQL. Keys from the two sources can never collide.
4. **ISO 4217 currency codes.** IBM currency names map to codes (`US Dollar` → `USD`, `Yuan` → `CNY`). Bitcoin has no ISO code, so it uses the common `XBT`. An unknown currency name stops the load rather than being guessed.
5. **Sent and received amounts kept apart.** IBM can pay in one currency and receive in another, so both sides are stored with their own currency. PaySim has one amount, so sent = received.
6. **PaySim time anchoring.** `event_ts = 2022-09-01 00:00 + (step − 1) hours`, which puts PaySim's 30 days in the same window as IBM HI-Small. The anchor is a parameter.
7. **PaySim currency is an assumption.** PaySim does not name a currency. Amounts are labelled `USD` (a parameter) so FX normalisation treats both sources the same way. This is stated in the data dictionary and is not a fact about the data.
8. **Labels unified, rule flags kept apart.** `is_suspicious` = IBM `Is Laundering` or PaySim `isFraud`. PaySim's own rule output `isFlaggedFraud` goes to `is_flagged_by_source` so it is never confused with ground truth. Payment format (IBM) and transaction type (PaySim) map to one `txn_type` list, and the raw value is kept in `source_txn_type`.

## Consequences

**Positive**
- Rules, features, the semantic model and the copilot are written once, against one schema.
- Lineage is kept: every row has `source_system`, `source_row_number` and its raw type.
- Re-runs are idempotent because IDs are deterministic, so Silver can `MERGE` on `transaction_id`.

**Negative / risks**
- **Source-specific columns are null for the other source** (balances for IBM, bank IDs for PaySim). Mitigation: nullability is documented per column; reports filter by `source_system` where needed.
- **PaySim time and currency are synthetic choices.** Mitigation: both are parameters in one place and are documented, so they can be changed without touching consumers.
- **PaySim merchant balances are always zero in the source.** Mitigation: payee balances are set to null when the payee is a merchant, so a zero is never read as a real balance.
- **IBM timestamps have no time zone.** They are treated as UTC.
