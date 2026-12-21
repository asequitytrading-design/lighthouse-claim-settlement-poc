"""gateway_agent: what Nebula set up in the AI gateway for each agent (ADR-039)

Revision ID: 0022_gateway_agent
Revises: 0021_use_case_scd2
Create Date: 2026-12-17

New table ``<mkt>.gateway_agent``: one row per agent with the result of the last write to the gateway and a
reference to the agent's key. The key itself is never stored: the gateway holds it, a person sees it once. The row is
working state, not history (who created or replaced a key is in the log), so it is updated in place and not SCD2.

Data migration in the same revision: none. The rows are written by the first check after the app starts
(``lighthouse_poc.platform.gateway_agents``).
"""
from lighthouse_poc.platform.migrations import run_sql

revision = "0022_gateway_agent"
down_revision = "0021_use_case_scd2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql(
        """CREATE TABLE IF NOT EXISTS {mkt}.gateway_agent (
        agent_id STRING NOT NULL COMMENT 'agent.agent_id (FK)',
        sync_status STRING NOT NULL COMMENT 'in_sync | failed',
        sync_detail STRING COMMENT 'Why the last write failed: unreachable | not_allowed | refused',
        key_ref STRING COMMENT 'The gateway''s ID of the key in use; never the key',
        key_created_at TIMESTAMP COMMENT 'When the key was created; set without key_ref: the gateway lost it',
        key_created_by STRING COMMENT 'principal.principal_id (FK) of the person who created it',
        created_at TIMESTAMP NOT NULL,
        updated_at TIMESTAMP NOT NULL,
        CONSTRAINT gateway_agent_pk PRIMARY KEY (agent_id)
    ) COMMENT 'Agents in the AI gateway: last write and key reference (ADR-039)'
    TBLPROPERTIES ('delta.columnMapping.mode' = 'name')""")


def downgrade() -> None:
    run_sql("DROP TABLE IF EXISTS {mkt}.gateway_agent")
