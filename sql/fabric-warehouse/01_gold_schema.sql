/*
    SentinelBank — Gold star schema (Fabric Warehouse)

    Shapes match the pandas reference build in src/sentinelbank/gold.py.
    Fabric Warehouse keys are NOT ENFORCED: integrity is checked in the build
    (gold._check_keys) and by the data quality checks on Silver.

    Run in the Warehouse SQL editor. Safe to re-run.
*/

IF NOT EXISTS (SELECT 1 FROM sys.schemas WHERE name = 'gold')
    EXEC ('CREATE SCHEMA gold');
GO

/* ---------- dim_date: one row per calendar day ---------- */
IF OBJECT_ID('gold.dim_date') IS NULL
BEGIN
    CREATE TABLE gold.dim_date
    (
        date_key        INT          NOT NULL,   -- YYYYMMDD
        [date]          DATE         NOT NULL,
        [year]          SMALLINT     NOT NULL,
        [month]         SMALLINT     NOT NULL,
        month_name      VARCHAR(10)  NOT NULL,
        [day]           SMALLINT     NOT NULL,
        day_of_week     SMALLINT     NOT NULL,   -- 1 = Monday
        day_name        VARCHAR(10)  NOT NULL,
        is_weekend      BIT          NOT NULL
    );
    ALTER TABLE gold.dim_date ADD CONSTRAINT pk_dim_date PRIMARY KEY NONCLUSTERED (date_key) NOT ENFORCED;
END;
GO

/* ---------- dim_currency ---------- */
IF OBJECT_ID('gold.dim_currency') IS NULL
BEGIN
    CREATE TABLE gold.dim_currency
    (
        currency_code   CHAR(3)      NOT NULL,
        currency_name   VARCHAR(40)  NOT NULL,
        is_crypto       BIT          NOT NULL,
        is_iso4217      BIT          NOT NULL    -- XBT (Bitcoin) is not an ISO code
    );
    ALTER TABLE gold.dim_currency ADD CONSTRAINT pk_dim_currency PRIMARY KEY NONCLUSTERED (currency_code) NOT ENFORCED;
END;
GO

/* ---------- dim_party: bank accounts (IBM) and wallets (PaySim) ---------- */
IF OBJECT_ID('gold.dim_party') IS NULL
BEGIN
    CREATE TABLE gold.dim_party
    (
        party_key       VARCHAR(60)  NOT NULL,   -- IBM:<bank_id>:<account> | PAYSIM:<wallet>
        source_system   VARCHAR(10)  NOT NULL,
        party_type      VARCHAR(10)  NOT NULL,   -- ACCOUNT | CUSTOMER | MERCHANT
        bank_id         INT          NULL,       -- IBM only
        account_id      VARCHAR(30)  NOT NULL,
        first_seen_ts   DATETIME2(6) NOT NULL,
        last_seen_ts    DATETIME2(6) NOT NULL,
        txn_out_count   BIGINT       NOT NULL,
        txn_in_count    BIGINT       NOT NULL
    );
    ALTER TABLE gold.dim_party ADD CONSTRAINT pk_dim_party PRIMARY KEY NONCLUSTERED (party_key) NOT ENFORCED;
END;
GO

/* ---------- fact_transaction ---------- */
IF OBJECT_ID('gold.fact_transaction') IS NULL
BEGIN
    CREATE TABLE gold.fact_transaction
    (
        transaction_id      VARCHAR(30)    NOT NULL,
        date_key            INT            NOT NULL,
        event_ts            DATETIME2(6)   NOT NULL,
        source_system       VARCHAR(10)    NOT NULL,
        channel             VARCHAR(20)    NOT NULL,
        txn_type            VARCHAR(20)    NOT NULL,
        payer_party_key     VARCHAR(60)    NOT NULL,
        payee_party_key     VARCHAR(60)    NOT NULL,
        amount_sent         DECIMAL(24,8)  NOT NULL,
        currency_sent       CHAR(3)        NOT NULL,
        amount_received     DECIMAL(24,8)  NOT NULL,
        currency_received   CHAR(3)        NOT NULL,
        is_cross_currency   BIT            NOT NULL,
        is_self_transfer    BIT            NOT NULL,
        is_suspicious       BIT            NOT NULL   -- ground-truth label: reporting and model training only
    );
    ALTER TABLE gold.fact_transaction ADD CONSTRAINT pk_fact_transaction PRIMARY KEY NONCLUSTERED (transaction_id) NOT ENFORCED;
    ALTER TABLE gold.fact_transaction ADD CONSTRAINT fk_fact_date     FOREIGN KEY (date_key)          REFERENCES gold.dim_date (date_key)          NOT ENFORCED;
    ALTER TABLE gold.fact_transaction ADD CONSTRAINT fk_fact_payer    FOREIGN KEY (payer_party_key)   REFERENCES gold.dim_party (party_key)        NOT ENFORCED;
    ALTER TABLE gold.fact_transaction ADD CONSTRAINT fk_fact_payee    FOREIGN KEY (payee_party_key)   REFERENCES gold.dim_party (party_key)        NOT ENFORCED;
    ALTER TABLE gold.fact_transaction ADD CONSTRAINT fk_fact_cur_sent FOREIGN KEY (currency_sent)     REFERENCES gold.dim_currency (currency_code) NOT ENFORCED;
    ALTER TABLE gold.fact_transaction ADD CONSTRAINT fk_fact_cur_recv FOREIGN KEY (currency_received) REFERENCES gold.dim_currency (currency_code) NOT ENFORCED;
END;
GO
