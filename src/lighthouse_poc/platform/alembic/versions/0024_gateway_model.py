"""gateway_model and gateway_agent.allowed_models: which model an alias uses, which agents may use it (ADR-039, AG4)

Revision ID: 0024_gateway_model
Revises: 0023_gateway_usage_agent
Create Date: 2026-12-17

``<mkt>.gateway_model`` gets one row for every change of an alias and is never updated: the newest row is the model the
gateway should use, the older ones say which model an earlier evaluation ran on. An alias without a row keeps what the
gateway has. ``gateway_agent.allowed_models`` empty means every alias, which is how agents worked until now; so no
existing row changes.
"""
from lighthouse_poc.platform.migrations import column_exists, run_sql

revision = "0024_gateway_model"
down_revision = "0023_gateway_usage_agent"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql(
        """CREATE TABLE IF NOT EXISTS {mkt}.gateway_model (
        change_id STRING NOT NULL COMMENT 'UUID',
        route STRING NOT NULL COMMENT 'The alias in the gateway, e.g. small',
        model STRING NOT NULL COMMENT 'The model behind it from changed_at on',
        previous_model STRING COMMENT 'The model the gateway had before',
        changed_by STRING NOT NULL COMMENT 'principal.principal_id (FK)',
        changed_at TIMESTAMP NOT NULL,
        CONSTRAINT gateway_model_pk PRIMARY KEY (change_id)
    ) COMMENT 'Changes of the model behind a gateway alias; the newest row counts (ADR-039)'
    TBLPROPERTIES ('delta.columnMapping.mode' = 'name')""")
    if not column_exists("mkt", "gateway_agent", "allowed_models"):
        run_sql("ALTER TABLE {mkt}.gateway_agent ADD COLUMNS (allowed_models STRING COMMENT "
                "'Aliases the agent may use, separated by commas; empty: all')")


def downgrade() -> None:
    run_sql("ALTER TABLE {mkt}.gateway_agent DROP COLUMNS IF EXISTS (allowed_models)",
            "DROP TABLE IF EXISTS {mkt}.gateway_model")
