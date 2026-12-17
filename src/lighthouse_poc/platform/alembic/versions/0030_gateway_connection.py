"""gateway_connection: the Kong connection given in the app (ADR-042, item X-41)

Revision ID: 0030_gateway_connection
Revises: 0029_model_catalog_edit
Create Date: 2026-12-17

At most one row. No row: the deployment's own settings count, which is how every environment worked until now. The key
and the Admin API token are encrypted before they are written (``platform/secret_box.py``); the key to read them is not
in the database.
"""
from lighthouse_poc.platform.migrations import run_sql

revision = "0030_gateway_connection"
down_revision = "0029_model_catalog_edit"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql(
        """CREATE TABLE IF NOT EXISTS {mkt}.gateway_connection (
        connection_id STRING NOT NULL COMMENT 'Always main',
        base_url STRING NOT NULL COMMENT 'Address model calls go to, without the route',
        key_header STRING NOT NULL COMMENT 'Header that carries the key',
        key_encrypted STRING COMMENT 'The platform key, encrypted; empty: from the deployment',
        admin_kind STRING NOT NULL COMMENT 'kong or none (agents and keys are managed elsewhere)',
        admin_url STRING COMMENT 'Address of the Admin API',
        admin_token_encrypted STRING COMMENT 'Admin API token, encrypted; empty: from the deployment or none',
        admin_workspace STRING COMMENT 'Kong workspace; empty: default',
        environment STRING NOT NULL COMMENT 'Name that marks what this Nebula created in the gateway',
        offered_models STRING COMMENT 'Models an alias may use, one per line',
        updated_by STRING NOT NULL COMMENT 'principal.principal_id (FK)',
        updated_at TIMESTAMP NOT NULL,
        CONSTRAINT gateway_connection_pk PRIMARY KEY (connection_id)
    ) COMMENT 'Connection to the AI gateway given in the app; no row: the deployment settings (ADR-042)'
    TBLPROPERTIES ('delta.columnMapping.mode' = 'name')""")


def downgrade() -> None:
    run_sql("DROP TABLE IF EXISTS {mkt}.gateway_connection")
