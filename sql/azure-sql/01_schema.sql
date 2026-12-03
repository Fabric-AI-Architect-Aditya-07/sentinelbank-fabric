/* =====================================================================
   SentinelBank — Azure SQL core-banking source schema
   ---------------------------------------------------------------------
   Purpose : Operational (OLTP) source that Fabric mirrors into OneLake.
   Source  : IBM AML HI-Small accounts file (see data/README.md)
   Notes   : - Every table has a primary key (required by Fabric Mirroring).
             - Natural keys are kept as-is so they join to the IBM
               transaction file without lookups.
             - Audit columns support incremental loads and lineage.
   ===================================================================== */

IF NOT EXISTS (SELECT 1 FROM sys.schemas WHERE name = 'core')
    EXEC ('CREATE SCHEMA core');
GO

/* ---------- Bank ---------- */
IF OBJECT_ID('core.bank', 'U') IS NULL
CREATE TABLE core.bank
(
    bank_id         INT             NOT NULL,
    bank_name       NVARCHAR(100)   NOT NULL,
    bank_country    NVARCHAR(60)    NULL,      -- derived from name where possible
    created_at_utc  DATETIME2(0)    NOT NULL CONSTRAINT df_bank_created  DEFAULT SYSUTCDATETIME(),
    updated_at_utc  DATETIME2(0)    NOT NULL CONSTRAINT df_bank_updated  DEFAULT SYSUTCDATETIME(),
    CONSTRAINT pk_bank PRIMARY KEY CLUSTERED (bank_id)
);
GO

/* ---------- Entity (account holder: person, company, ...) ---------- */
IF OBJECT_ID('core.entity', 'U') IS NULL
CREATE TABLE core.entity
(
    entity_id       VARCHAR(20)     NOT NULL,
    entity_name     NVARCHAR(100)   NOT NULL,
    entity_type     NVARCHAR(40)    NOT NULL,  -- Corporation, Partnership, Sole Proprietorship, ...
    created_at_utc  DATETIME2(0)    NOT NULL CONSTRAINT df_entity_created DEFAULT SYSUTCDATETIME(),
    updated_at_utc  DATETIME2(0)    NOT NULL CONSTRAINT df_entity_updated DEFAULT SYSUTCDATETIME(),
    CONSTRAINT pk_entity PRIMARY KEY CLUSTERED (entity_id)
);
GO

/* ---------- Account ---------- */
IF OBJECT_ID('core.account', 'U') IS NULL
CREATE TABLE core.account
(
    bank_id         INT             NOT NULL,
    account_number  VARCHAR(20)     NOT NULL,
    entity_id       VARCHAR(20)     NOT NULL,
    account_status  VARCHAR(10)     NOT NULL CONSTRAINT df_account_status DEFAULT 'ACTIVE',
    created_at_utc  DATETIME2(0)    NOT NULL CONSTRAINT df_account_created DEFAULT SYSUTCDATETIME(),
    updated_at_utc  DATETIME2(0)    NOT NULL CONSTRAINT df_account_updated DEFAULT SYSUTCDATETIME(),
    CONSTRAINT pk_account        PRIMARY KEY CLUSTERED (bank_id, account_number),
    CONSTRAINT fk_account_bank   FOREIGN KEY (bank_id)   REFERENCES core.bank (bank_id),
    CONSTRAINT fk_account_entity FOREIGN KEY (entity_id) REFERENCES core.entity (entity_id),
    CONSTRAINT ck_account_status CHECK (account_status IN ('ACTIVE', 'FROZEN', 'CLOSED'))
);
GO

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'ix_account_entity' AND object_id = OBJECT_ID('core.account'))
    CREATE INDEX ix_account_entity ON core.account (entity_id);
GO

/* ---------- Quick check ---------- */
SELECT s.name AS schema_name, t.name AS table_name
FROM sys.tables t
JOIN sys.schemas s ON s.schema_id = t.schema_id
WHERE s.name = 'core'
ORDER BY t.name;
