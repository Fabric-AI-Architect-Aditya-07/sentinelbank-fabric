# ADR-007: Investigator copilot through a read-only MCP server

- **Status:** Accepted
- **Date:** 2026-12-12
- **Deciders:** Aditya Ahire

## Context

An investigator working the ranked queue (ADR-005, ADR-006) needs to understand a case: who the party is, which rule fired, which transactions are behind it and why the model put it near the top. Claude can write that summary if it can read the case. It must not be able to read more than the investigator could, change anything, or see the ground-truth label.

## Options considered

| Option | Pros | Cons |
|---|---|---|
| **A. A small MCP server with read-only case tools** | Works with Claude Desktop and any MCP client; tools return only what triage needs; same access scope as the semantic model | One more service to run |
| B. Give Claude SQL access to the Warehouse | No code | Sees every table and the label; no scope by investigator; hard to audit |
| C. Fabric Data Agent over the semantic model | Managed, inherits row-level security | Not available on trial capacity (ADR-001); no control over what is returned |

## Decision

Use **Option A**: [`src/sentinelbank/copilot/`](../../src/sentinelbank/copilot/).

1. **Four read-only tools.**

   | Tool | Returns |
   |---|---|
   | `list_alerts` | The queue for a day or rule, highest priority first |
   | `get_alert` | One case: rule, party, score, linked transactions and the reasons for the score |
   | `get_party` | A party's activity counts and its alerts |
   | `explain_transaction` | The features that raised or lowered one transaction's score |

   No tool writes, sends or closes anything. Closing a case stays with the investigator in the case system.
2. **Reasons come from the model, not from Claude.** Each feature's contribution is its standardised value times its coefficient (ADR-005), so Claude reports reasons the model actually used instead of inventing them.
3. **The label never leaves the server.** `is_suspicious` and `is_holdout` are dropped when the case data is loaded, and a test checks no tool output contains them.
4. **Same scope as the semantic model.** `SENTINELBANK_COPILOT_SCOPE` is `all`, `wallets` or a list of bank IDs, matching the `AML Manager`, `Wallet Investigator` and `Bank Investigator` roles. Out-of-scope alerts and parties answer "not found", so the copilot does not reveal that they exist. The scope is set by whoever starts the server, never by a tool argument.
5. **Bounded output.** Lists are capped (50 alerts, 25 transactions per case) so one call cannot dump the dataset into a conversation.
6. **Data source.** Locally the server builds the case data from the sample at start-up, with the same code as `build_gold.py`. In Fabric the same tools would read the Gold tables through the Warehouse SQL endpoint with the investigator's own identity.

## Consequences

**Positive**
- An investigator asks "summarise today's top case" and gets an answer grounded in the alert, its transactions and the model's own reasons.
- What the copilot can see is reviewed in one small module, with tests.

**Negative / risks**
- **Scope is enforced by the server, not by the data platform.** Locally the server reads all data and filters it; in Fabric it must use the investigator's identity so the platform enforces access too.
- **Case data is untrusted text to Claude.** Party keys and other fields come from source systems; the tools return data only, and Claude should treat it as such.
- **Start-up builds the data** (about 10 seconds on the sample) until it reads Gold directly.
- **Not a decision maker.** The copilot summarises and explains; filing a report or closing a case remains a human decision.
