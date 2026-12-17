"""model_alias: a stable name, display name and description per model, with SCD2 history (ADR-040)

Revision ID: 0027_model_alias
Revises: 0025_gateway_agent_stop
Create Date: 2026-12-17

New table ``<mkt>.model_alias``: per model key of config/model_catalog.yaml, the alias people choose models by,
a display name and a description, with who created and who last changed it and when. Like ``agent`` and
``use_case`` it is SCD2: an edit adds a version of the row and closes the old one; nothing is deleted. The model
itself (role, status, route, prices) stays in ``model_catalog`` and ``model_price``; ``model_key`` refers to
``model_catalog.model_key`` (named in the column comment, not declared: that key carries ``valid_from``).

Data migration in the same revision: none. The rows come from config/model_aliases.yaml through
``lighthouse platform models sync`` (local setup and notebook 02 run it) and from the Model catalog page.
"""
from lighthouse_poc.platform.migrations import run_sql

revision = "0027_model_alias"
down_revision = "0025_gateway_agent_stop"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql(
        """CREATE TABLE IF NOT EXISTS {mkt}.model_alias (
        model_key STRING NOT NULL COMMENT 'model_catalog.model_key (FK): the model',
        alias STRING COMMENT 'Stable name people and agents choose the model by (unique among current rows)',
        display_name STRING COMMENT 'Name shown on the pages',
        description STRING COMMENT 'What the model is for',
        created_by STRING NOT NULL COMMENT 'Who gave the model its first row',
        created_at TIMESTAMP NOT NULL,
        updated_by STRING NOT NULL COMMENT 'Who made this version',
        updated_at TIMESTAMP NOT NULL,
        is_active BOOLEAN NOT NULL COMMENT 'FALSE once retired (ADR-037)',
        retired_at TIMESTAMP, retired_by STRING,
        valid_from TIMESTAMP NOT NULL COMMENT 'SCD2: this version holds from',
        valid_to TIMESTAMP COMMENT 'SCD2: until (NULL = current)',
        is_current BOOLEAN NOT NULL COMMENT 'SCD2: the current version',
        CONSTRAINT model_alias_pk PRIMARY KEY (model_key, valid_from)
    ) COMMENT 'Model aliases with display name and description; SCD2 (ADR-040)'
    TBLPROPERTIES ('delta.columnMapping.mode' = 'name')""")


def downgrade() -> None:
    run_sql("DROP TABLE IF EXISTS {mkt}.model_alias")
