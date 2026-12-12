# Investigator copilot

Claude reads alert cases through a read-only MCP server. Design and limits: [ADR-007](adr/ADR-007-investigator-copilot.md). Code: [`src/sentinelbank/copilot/`](../src/sentinelbank/copilot/).

## Tools

| Tool | Arguments | Returns |
|---|---|---|
| `list_alerts` | `date` (YYYY-MM-DD, optional), `rule_id` (optional), `limit` (1–50) | One day's queue, highest priority first |
| `get_alert` | `alert_id` | Alert, rule and typology, party, up to 25 linked transactions, score reasons |
| `get_party` | `party_key` | Activity counts, first and last seen, alerts |
| `explain_transaction` | `transaction_id` (an alerted one) | Up to 3 features that raised and 3 that lowered its score |

All four are marked read-only. None returns the ground-truth label.

## Access scope

Set by whoever starts the server, in `SENTINELBANK_COPILOT_SCOPE`. It matches the semantic model roles (ADR-006):

| Value | Sees | Role |
|---|---|---|
| `all` | Every alert | AML Manager |
| `wallets` | PaySim wallets | Wallet Investigator |
| `10,70` | IBM parties at banks 10 and 70 | Bank Investigator |

With no value the server does not start. Alerts outside the scope answer "not found".

## Try it locally

```powershell
pip install -r requirements.txt
python scripts/copilot_smoke_test.py                                  # start the server over stdio and open the top case
python scripts/copilot_smoke_test.py --scope 10,70 --date 2022-09-01  # as a bank investigator
```

## Connect Claude Desktop

Add the server to `claude_desktop_config.json` (Claude Desktop → Settings → Developer → Edit Config), with your own paths, then restart Claude Desktop:

```json
{
  "mcpServers": {
    "sentinelbank": {
      "command": "C:\\path\\to\\sentinelbank-fabric\\.venv\\Scripts\\python.exe",
      "args": ["C:\\path\\to\\sentinelbank-fabric\\scripts\\run_copilot_server.py"],
      "env": { "SENTINELBANK_COPILOT_SCOPE": "all" }
    }
  }
}
```

The server builds the case data from the sample at start-up, which takes about 10 seconds.

Questions to try:

- "Show me the top 5 alerts for 8 September 2022."
- "Summarise the top case: who is involved, what happened and why it ranks high."
- "Which features pushed transaction IBM-… up the queue?"
- "What other alerts does this party have?"

The copilot summarises and explains. Filing a report or closing a case stays with the investigator.
