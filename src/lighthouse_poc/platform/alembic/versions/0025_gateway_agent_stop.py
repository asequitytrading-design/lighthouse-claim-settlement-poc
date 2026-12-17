"""gateway_agent: an administrator's stop of an agent's model calls (ADR-039, item AG7)

Revision ID: 0025_gateway_agent_stop
Revises: 0024_gateway_model
Create Date: 2026-12-17

Three columns on ``<mkt>.gateway_agent``: when the agent was stopped, by whom and why. Empty means not stopped, so no
existing row changes. Who stopped and resumed an agent over time is in the log.
"""
from lighthouse_poc.platform.migrations import column_exists, run_sql

revision = "0025_gateway_agent_stop"
down_revision = "0024_gateway_model"
branch_labels = None
depends_on = None

COLUMNS = (("stopped_at", "TIMESTAMP", "When an administrator stopped the agent; empty: not stopped"),
           ("stopped_by", "STRING", "principal.principal_id (FK) of the administrator"),
           ("stop_reason", "STRING", "Why, in the words of the administrator"))


def upgrade() -> None:
    for name, kind, comment in COLUMNS:
        if not column_exists("mkt", "gateway_agent", name):
            run_sql(f"ALTER TABLE {{mkt}}.gateway_agent ADD COLUMNS ({name} {kind} COMMENT '{comment}')")


def downgrade() -> None:
    run_sql("ALTER TABLE {mkt}.gateway_agent DROP COLUMNS IF EXISTS (stopped_at, stopped_by, stop_reason)")
