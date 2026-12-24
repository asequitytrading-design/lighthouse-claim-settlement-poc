"""model_register and model_decision: which models may be used (MM8, docs/spec-model-management.md, ADR-054)

Revision ID: 0039_model_register
Revises: 0038_model_notice
Create Date: 2026-12-23

``model_register`` is the list of what is allowed (a provider's model or family, versions, platforms), slowly changing like
``model_catalog``: an edit closes the current row and opens the next, nothing is deleted. ``model_decision`` is the record of
each decision, never changed after it was written. ``model_catalog`` names its register entry, version and platform in three
new columns, empty for every model until a person saves one.

All three structures start empty and nothing reads them while the profile's ``model_register.mode`` is ``off`` (the
default), so an environment behaves exactly as it did until someone fills the register and switches the mode.
Re-runnable: tables ``IF NOT EXISTS``, columns added only when missing.
"""
from lighthouse_poc.platform.migrations import column_exists, run_sql

revision = "0039_model_register"
down_revision = "0038_model_notice"
branch_labels = None
depends_on = None

CATALOG_COLUMNS = (
    ("register_id", "The register entry that allows this model; empty until a person chooses it"),
    ("model_version", "The version of the model, matched against the versions of its register entry"),
    ("platform", "Where the model runs, matched against the platforms of its register entry"),
)


def upgrade() -> None:
    run_sql(
        """CREATE TABLE IF NOT EXISTS {mkt}.model_register (
        register_id STRING NOT NULL COMMENT 'Stable ID of the entry, kept over its versions',
        provider STRING NOT NULL COMMENT 'Who makes the model',
        model STRING NOT NULL COMMENT 'A model name or a family',
        versions STRING COMMENT 'Empty: no version; exact 4.6; range 4.5-4.8; major 6.x',
        platforms ARRAY<STRING> COMMENT 'Where it may run; empty: any platform',
        type STRING NOT NULL COMMENT 'chat | embeddings | speech | other',
        released_on DATE,
        retires_on DATE COMMENT 'Empty: not announced',
        status STRING NOT NULL COMMENT 'proposed | allowed | rejected | withdrawn',
        uses ARRAY<STRING> COMMENT 'Allowed roles: app | judge | embedding (enforced)',
        conditions STRING COMMENT 'Shown, not enforced',
        review_on DATE,
        reference STRING COMMENT 'Where the approval is recorded',
        note STRING,
        proposed_by STRING NOT NULL COMMENT 'Who saved this version: name or e-mail, as in model_catalog.edited_by',
        valid_from TIMESTAMP NOT NULL,
        valid_to TIMESTAMP,
        is_current BOOLEAN NOT NULL,
        CONSTRAINT model_register_pk PRIMARY KEY (register_id, valid_from)
    ) COMMENT 'Which models may be used; SCD2, one current row per entry (MM8)'
    TBLPROPERTIES ('delta.columnMapping.mode' = 'name')""")
    run_sql(
        """CREATE TABLE IF NOT EXISTS {mkt}.model_decision (
        decision_id STRING NOT NULL,
        register_id STRING NOT NULL COMMENT 'model_register.register_id',
        decision STRING NOT NULL COMMENT 'allowed | rejected | withdrawn',
        uses ARRAY<STRING>,
        conditions STRING,
        rationale STRING,
        reference STRING,
        review_on DATE,
        assessment_id STRING COMMENT 'The assessment it rests on, when there is one (MM10)',
        source STRING NOT NULL COMMENT 'app | csv',
        decided_by STRING NOT NULL,
        decided_at TIMESTAMP NOT NULL,
        CONSTRAINT model_decision_pk PRIMARY KEY (decision_id)
    ) COMMENT 'Decisions on register entries; written once, never changed (MM8)'
    TBLPROPERTIES ('delta.columnMapping.mode' = 'name')""")
    for name, comment in CATALOG_COLUMNS:
        if not column_exists("mkt", "model_catalog", name):
            run_sql(f"ALTER TABLE {{mkt}}.model_catalog ADD COLUMNS ({name} STRING COMMENT '{comment}')")


def downgrade() -> None:
    run_sql("ALTER TABLE {mkt}.model_catalog DROP COLUMNS IF EXISTS (register_id, model_version, platform)")
    run_sql("DROP TABLE IF EXISTS {mkt}.model_decision")
    run_sql("DROP TABLE IF EXISTS {mkt}.model_register")
