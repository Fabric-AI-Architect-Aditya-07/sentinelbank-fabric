# ADR-006: Direct Lake semantic model and row-level security

- **Status:** Accepted
- **Date:** 2026-12-11
- **Deciders:** Aditya Ahire

## Context

Investigators need one place to triage alerts: ranked by the model (ADR-005), with the rule, the party and the linked transactions. The Gold star schema holds transactions but no alerts. Two constraints shape the design:

- **Access differs by person.** A bank investigator should see only alerts on accounts at their own banks. A wallet investigator should see only PaySim parties. An AML manager sees everything.
- **The label is not for investigators.** `is_suspicious` is the simulator's ground truth. It is needed to measure the rules and the model, but showing it in triage would give away the answer.

## Options considered

| Option | Pros | Cons |
|---|---|---|
| **A. Direct Lake model on the Warehouse, security in the model** | No import refresh; security is versioned with the model as TMDL; stays in Direct Lake | Protects only access through the model |
| B. Import model | Every modelling feature | Second copy of the data, refresh to schedule |
| C. Direct Lake with security in the Warehouse (T-SQL) | Covers SQL users as well | Queries on secured tables fall back to DirectQuery and lose Direct Lake speed |

## Decision

Use **Option A**, stored as TMDL in [`powerbi/SentinelBank.SemanticModel`](../../powerbi/SentinelBank.SemanticModel).

1. **Alerts join Gold.** New tables: `dim_rule`, `fact_alert` (one row per alert) and `fact_alert_transaction` (one row per alert and linked transaction). DDL: [`02_alert_schema.sql`](../../sql/fabric-warehouse/02_alert_schema.sql).
2. **Alert drill-through has its own table.** A payee's alert links to payments sent by parties at other banks. If the drill-through used `fact_transaction`, row security on the payer would hide those rows. `fact_alert_transaction` is secured through its alert instead: whoever may see the alert sees all of its transactions, including the counterparty keys.
3. **Roles.**

   | Role | Rows | `is_suspicious` |
   |---|---|---|
   | `AML Manager` | All | Visible |
   | `Bank Investigator` | Parties at the banks listed for the user in `gold.security_user_bank` | Hidden |
   | `Wallet Investigator` | PaySim parties | Hidden |

   The filter sits on `dim_party` and reaches the facts through relationships. A user with no row in `security_user_bank` sees nothing.
4. **`fact_transaction` relates to `dim_party` through the payer only.** An inactive payee relationship would need `USERELATIONSHIP`, which returns an error on tables constrained by row-level security. So restricted roles see payments *sent by* their parties in `fact_transaction`; payments received are available per party as `dim_party[txn_in_count]`.
5. **Evaluation uses held-out days only.** The model trained on the earlier alerts, so `fact_alert` carries `is_holdout` and the evaluation measures filter on it.
6. **Checked without Fabric.** A Python check compares the model with the Warehouse DDL: tables, columns, types, relationships and the columns used in DAX. It also confirms that no measure outside the evaluation folder depends on the hidden label. CI then loads the model with Microsoft's own TMDL parser.

## Consequences

**Positive**
- Triage needs no import refresh, and one role change is one reviewed commit.
- A renamed Gold column fails CI instead of breaking a report.

**Negative / risks**
- **Model security is not data security.** It applies to Viewers of the model. Workspace Admins, Members and Contributors, and anyone with direct Warehouse or OneLake access, bypass it. Investigators must get only the app or Viewer access, and the model should read the Warehouse through a fixed identity.
- **Evaluation measures return an error for investigators**, because they read a hidden column. They belong on a manager-only page.
- **One role per user.** Row security from one role does not combine with hidden columns from another; a user in two such roles gets errors.
- **Not yet run in Fabric.** The files are checked locally; Direct Lake framing, the roles and the DAX results still need a test in a workspace.
