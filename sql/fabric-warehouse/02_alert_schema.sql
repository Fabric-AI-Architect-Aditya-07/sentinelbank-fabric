/*
    SentinelBank — Gold alert tables and model security (Fabric Warehouse, ADR-006)

    Run after 01_gold_schema.sql. Shapes match build_gold_alerts() in
    src/sentinelbank/gold.py. Keys are NOT ENFORCED. Safe to re-run.
*/

/* ---------- dim_rule: one row per detection rule ---------- */
IF OBJECT_ID('gold.dim_rule') IS NULL
BEGIN
    CREATE TABLE gold.dim_rule
    (
        rule_id         VARCHAR(20)  NOT NULL,
        rule_name       VARCHAR(30)  NOT NULL,
        typology        VARCHAR(100) NOT NULL
    );
    ALTER TABLE gold.dim_rule ADD CONSTRAINT pk_dim_rule PRIMARY KEY NONCLUSTERED (rule_id) NOT ENFORCED;
END;
GO

/* ---------- fact_alert: one row per rule, party and day ---------- */
IF OBJECT_ID('gold.fact_alert') IS NULL
BEGIN
    CREATE TABLE gold.fact_alert
    (
        alert_id              VARCHAR(30)   NOT NULL,
        date_key              INT           NOT NULL,
        rule_id               VARCHAR(20)   NOT NULL,
        party_key             VARCHAR(60)   NOT NULL,
        txn_count             INT           NOT NULL,
        total_amount_usd      DECIMAL(24,8) NOT NULL,
        ml_score              FLOAT         NOT NULL,   -- ranking score, not a probability
        ml_rank_in_day        INT           NOT NULL,   -- 1 = work first
        ml_top_transaction_id VARCHAR(30)   NOT NULL,
        is_holdout            BIT           NOT NULL,   -- raised after the model's training days
        is_suspicious         BIT           NOT NULL    -- ground-truth label: evaluation only
    );
    ALTER TABLE gold.fact_alert ADD CONSTRAINT pk_fact_alert  PRIMARY KEY NONCLUSTERED (alert_id) NOT ENFORCED;
    ALTER TABLE gold.fact_alert ADD CONSTRAINT fk_alert_date  FOREIGN KEY (date_key)  REFERENCES gold.dim_date (date_key)   NOT ENFORCED;
    ALTER TABLE gold.fact_alert ADD CONSTRAINT fk_alert_rule  FOREIGN KEY (rule_id)   REFERENCES gold.dim_rule (rule_id)    NOT ENFORCED;
    ALTER TABLE gold.fact_alert ADD CONSTRAINT fk_alert_party FOREIGN KEY (party_key) REFERENCES gold.dim_party (party_key) NOT ENFORCED;
END;
GO

/* ---------- fact_alert_transaction: the transactions behind each alert ---------- */
IF OBJECT_ID('gold.fact_alert_transaction') IS NULL
BEGIN
    CREATE TABLE gold.fact_alert_transaction
    (
        alert_id            VARCHAR(30)   NOT NULL,
        transaction_id      VARCHAR(30)   NOT NULL,
        event_ts            DATETIME2(6)  NOT NULL,
        txn_type            VARCHAR(20)   NOT NULL,
        direction           VARCHAR(3)    NOT NULL,   -- OUT | IN, seen from the alerted party
        counterparty_key    VARCHAR(60)   NOT NULL,
        amount_usd          DECIMAL(24,8) NOT NULL,
        is_top_transaction  BIT           NOT NULL    -- the transaction that set the alert's ml_score
    );
    ALTER TABLE gold.fact_alert_transaction ADD CONSTRAINT pk_fact_alert_transaction PRIMARY KEY NONCLUSTERED (alert_id, transaction_id) NOT ENFORCED;
    ALTER TABLE gold.fact_alert_transaction ADD CONSTRAINT fk_alert_txn_alert FOREIGN KEY (alert_id) REFERENCES gold.fact_alert (alert_id) NOT ENFORCED;
END;
GO

/* ---------- security_user_bank: which banks each investigator may see ----------
   Filled per environment; user names never go into the repo. */
IF OBJECT_ID('gold.security_user_bank') IS NULL
BEGIN
    CREATE TABLE gold.security_user_bank
    (
        user_principal_name VARCHAR(256) NOT NULL,
        bank_id             INT          NOT NULL
    );
    ALTER TABLE gold.security_user_bank ADD CONSTRAINT pk_security_user_bank PRIMARY KEY NONCLUSTERED (user_principal_name, bank_id) NOT ENFORCED;
END;
GO
