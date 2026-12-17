"""model_catalog and model_price: edited in the app; model_alias removed (ADR-041, item X-40)

Revision ID: 0029_model_catalog_edit
Revises: 0028_default_org_name
Create Date: 2026-12-17

``model_catalog`` gets the gateway route and model name given in the app, and ``edited_by``: empty for a row that follows
``config/model_catalog.yaml``, filled once a person saved it. ``model_price`` gets ``edited_by`` for the same reason.

Data migration: an agent version that stored a model's alias (revision 0027) gets the model's key back, then
``model_alias`` is dropped. Downgrade creates it empty.
"""
from lighthouse_poc.platform.migrations import column_exists, run_sql

revision = "0029_model_catalog_edit"
down_revision = "0028_default_org_name"
branch_labels = None
depends_on = None

COLUMNS = (("model_catalog", "gateway_route", "Route in the gateway, given in the app; empty: as in the profile"),
           ("model_catalog", "gateway_model", "Model name sent to the gateway, given in the app; empty: as in the profile"),
           ("model_catalog", "edited_by", "Who saved this version in the app; empty: it follows config/model_catalog.yaml"),
           ("model_price", "edited_by", "Who gave this price in the app; empty: it follows config/model_pricing.yaml"))


def upgrade() -> None:
    for table, name, comment in COLUMNS:
        if not column_exists("mkt", table, name):
            run_sql(f"ALTER TABLE {{mkt}}.{table} ADD COLUMNS ({name} STRING COMMENT '{comment}')")
    run_sql("CREATE TABLE IF NOT EXISTS {mkt}.model_alias (model_key STRING, alias STRING, is_current BOOLEAN)")   # re-run
    for column in ("model_key", "judge_model_key"):
        key = (f"(SELECT max(a.model_key) FROM {{mkt}}.model_alias a WHERE a.alias = agent_version.{column} "
               "AND a.is_current = TRUE)")
        run_sql(f"UPDATE {{mkt}}.agent_version SET {column} = {key} WHERE {column} IN "
                "(SELECT alias FROM {mkt}.model_alias WHERE is_current = TRUE AND alias IS NOT NULL)")
    run_sql("DROP TABLE IF EXISTS {mkt}.model_alias")


def downgrade() -> None:
    run_sql(
        """CREATE TABLE IF NOT EXISTS {mkt}.model_alias (
        model_key STRING NOT NULL, alias STRING, display_name STRING, description STRING,
        created_by STRING NOT NULL, created_at TIMESTAMP NOT NULL, updated_by STRING NOT NULL, updated_at TIMESTAMP NOT NULL,
        is_active BOOLEAN NOT NULL, retired_at TIMESTAMP, retired_by STRING,
        valid_from TIMESTAMP NOT NULL, valid_to TIMESTAMP, is_current BOOLEAN NOT NULL,
        CONSTRAINT model_alias_pk PRIMARY KEY (model_key, valid_from)
    ) COMMENT 'Model aliases with display name and description; SCD2 (ADR-040)'
    TBLPROPERTIES ('delta.columnMapping.mode' = 'name')""",
        "ALTER TABLE {mkt}.model_catalog DROP COLUMNS IF EXISTS (gateway_route, gateway_model, edited_by)",
        "ALTER TABLE {mkt}.model_price DROP COLUMNS IF EXISTS (edited_by)")
