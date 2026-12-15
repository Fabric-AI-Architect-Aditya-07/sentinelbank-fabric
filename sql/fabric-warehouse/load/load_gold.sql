/*
    SentinelBank — load Gold from the Lakehouse into the Warehouse (ADR-009)

    Run after the 03_gold_build notebook. Reads the gold_* Delta tables through
    the Lakehouse SQL endpoint (cross-database query in the same workspace) and
    replaces the Warehouse Gold tables in one transaction, so reports never see
    a half-loaded state. gold.security_user_bank is not touched.

    Assumes the Lakehouse is named SentinelBank_Lakehouse. Not run by
    deploy_fabric.py: loading data is a scheduled job, not a deployment.
*/

BEGIN TRANSACTION;

DELETE FROM gold.fact_alert_transaction;
DELETE FROM gold.fact_alert;
DELETE FROM gold.fact_transaction;
DELETE FROM gold.dim_rule;
DELETE FROM gold.dim_party;
DELETE FROM gold.dim_currency;
DELETE FROM gold.dim_date;

INSERT INTO gold.dim_date (date_key, [date], [year], [month], month_name, [day], day_of_week, day_name, is_weekend)
SELECT date_key, [date], [year], [month], month_name, [day], day_of_week, day_name, is_weekend
FROM [SentinelBank_Lakehouse].[dbo].[gold_dim_date];

INSERT INTO gold.dim_currency (currency_code, currency_name, is_crypto, is_iso4217)
SELECT currency_code, currency_name, is_crypto, is_iso4217
FROM [SentinelBank_Lakehouse].[dbo].[gold_dim_currency];

INSERT INTO gold.dim_party (party_key, source_system, party_type, bank_id, account_id, first_seen_ts, last_seen_ts, txn_out_count, txn_in_count)
SELECT party_key, source_system, party_type, bank_id, account_id, first_seen_ts, last_seen_ts, txn_out_count, txn_in_count
FROM [SentinelBank_Lakehouse].[dbo].[gold_dim_party];

INSERT INTO gold.dim_rule (rule_id, rule_name, typology)
SELECT rule_id, rule_name, typology
FROM [SentinelBank_Lakehouse].[dbo].[gold_dim_rule];

INSERT INTO gold.fact_transaction (transaction_id, date_key, event_ts, source_system, channel, txn_type, payer_party_key, payee_party_key, amount_sent, currency_sent, amount_received, currency_received, is_cross_currency, is_self_transfer, is_suspicious)
SELECT transaction_id, date_key, event_ts, source_system, channel, txn_type, payer_party_key, payee_party_key, amount_sent, currency_sent, amount_received, currency_received, is_cross_currency, is_self_transfer, is_suspicious
FROM [SentinelBank_Lakehouse].[dbo].[gold_fact_transaction];

INSERT INTO gold.fact_alert (alert_id, date_key, rule_id, party_key, txn_count, total_amount_usd, ml_score, ml_rank_in_day, ml_top_transaction_id, is_holdout, is_suspicious)
SELECT alert_id, date_key, rule_id, party_key, txn_count, total_amount_usd, ml_score, ml_rank_in_day, ml_top_transaction_id, is_holdout, is_suspicious
FROM [SentinelBank_Lakehouse].[dbo].[gold_fact_alert];

INSERT INTO gold.fact_alert_transaction (alert_id, transaction_id, event_ts, txn_type, direction, counterparty_key, amount_usd, is_top_transaction)
SELECT alert_id, transaction_id, event_ts, txn_type, direction, counterparty_key, amount_usd, is_top_transaction
FROM [SentinelBank_Lakehouse].[dbo].[gold_fact_alert_transaction];

COMMIT TRANSACTION;
