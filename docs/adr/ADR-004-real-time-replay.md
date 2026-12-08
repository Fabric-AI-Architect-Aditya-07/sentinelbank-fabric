# ADR-004: Real-time ingestion by replaying transactions into Eventstream

- **Status:** Accepted
- **Date:** 2026-12-08
- **Deciders:** Aditya Ahire

## Context

The detection rules (ADR-003) are meant to run on transactions as they happen. The sources are static files, so there is no live feed to connect to. A stream has to be produced from the files in a way that:

- keeps the original order and spacing of events (event time), so daily windows behave as they would live;
- can run faster than real time (two weeks of IBM data in minutes);
- can be tested locally and in CI, with no Fabric or Azure;
- gives the same alerts as the batch baseline, so the real-time path can be checked against it.

## Options considered

| Option | Pros | Cons |
|---|---|---|
| **A. Python replay script → Eventstream custom endpoint (Event Hubs protocol), with a local file sink** | Full control of order, speed and volume; same script runs locally to a file and in Fabric to Eventstream; no extra Azure service | One more script to maintain |
| B. Eventstream "sample data" source | No code | Fixed Microsoft sample schemas, not our transactions |
| C. Load files straight into the Eventhouse | Simple | Not a stream; nothing real time to demonstrate |

## Decision

Use **Option A**.

1. **One event per transaction**, a flat JSON object with the `silver.fact_transaction` columns (ADR-002) plus `schema_version` and `emitted_at`. Timestamps are ISO 8601 UTC strings; missing values are `null`. Format and round trip: [`src/sentinelbank/events.py`](../../src/sentinelbank/events.py).
2. **Event-time order.** Events are sent sorted by `event_ts` (ties by `source_system`, then `source_row_number`), so a consumer never sees a day's events out of order.
3. **Speed factor.** The gap between two events is the gap in event time divided by `--speed` (e.g. `3600` = one hour of data per second). `--speed 0` sends as fast as possible, which CI uses.
4. **Sinks.** `file` (JSON Lines, the default), `stdout`, and `eventhub` for the Eventstream custom endpoint. The connection string is read from an environment variable and never passed on the command line or stored in the repo.
5. **At-least-once delivery.** A replay can be re-run or resumed, so the same event may arrive twice. Consumers de-duplicate on `transaction_id`, and the Alerts table already skips alert IDs it has (ADR-003), so a repeat does not create repeat alerts.
6. **Batch parity.** A local micro-batch consumer reads the replayed events day by day and runs the same rules. Its alerts must equal the batch alerts; CI checks this on the sample.

## Consequences

**Positive**
- The real-time path can be shown end to end without Fabric: replay → consume → alerts, equal to the batch baseline.
- The same script feeds Eventstream later, with no change to the event format.
- Re-runs are safe because of deterministic IDs and de-duplication.

**Negative / risks**
- **Replayed data is not live data.** `emitted_at` (send time) and `event_ts` (business time) differ; rules use `event_ts`. Dashboards must say which time they show.
- **The `eventhub` sink needs the optional `azure-eventhub` package** and is not exercised in CI against a real endpoint; it is unit-tested with a stand-in client.
- **Daily windows close only when the next day's first event arrives** in the local consumer. In the Eventhouse the scheduled `DetectAlerts(1d)` re-evaluates the current day, so alerts can appear during the day.
