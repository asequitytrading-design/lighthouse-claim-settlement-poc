"""Agent Registry Marketplace: the agents configured in config/evals/*.yaml (one prompt per agent)

Revision ID: 0016_agent_marketplace
Revises: 0015_eval_config
Create Date: 2026-12-14

Data only, in the tables of revision 0009 (agent, agent_version, agent_tool). Every evaluation spec with
an `agent:` block (config/evals/<use case>.yaml) is one marketplace agent: it runs that spec's prompt_name
and is evaluated with that spec, so an agent and its prompt are one to one (the loader refuses two agents
on one prompt). Shipped: claim_intake_triage and claim_evidence_request.

Rows are inserted when missing and never overwritten (an edited entry survives a re-run). After a change
in the files, `lighthouse platform agents sync` writes them (it also updates the agent rows). Configuration
only: no prompt text, no person (created_by is the seed placeholder). org_id stays NULL, which revision 0010
reads as AgenticPlatform; the sync never changes org_id or the owner, so an assignment made later is kept.
"""
from lighthouse_poc.platform.agent_registry import (DEFAULT_AGENT_ID, SEED_USER, TABLES, insert_missing_sql,
                                                    marketplace_rows)
from lighthouse_poc.platform.dialect import PostgresDialect
from lighthouse_poc.platform.migrations import per_dialect, run_sql
from lighthouse_poc.platform.sql import literal

revision = "0016_agent_marketplace"
down_revision = "0015_eval_config"
branch_labels = None
depends_on = None


def _braces(sql: str) -> str:
    return sql.replace("{", "{{").replace("}", "}}")      # values pass through the placeholder renderer


def _statement(table: str, row: dict, quote, now: str) -> str:
    """The shared insert-when-missing SQL with the {mkt} placeholder (values' braces escaped)."""
    return _braces(insert_missing_sql(table, row, "@MKT@", quote, now)).replace("@MKT@", "{mkt}")


def _seed(rows: dict, table: str) -> list:
    pg = PostgresDialect()
    return [per_dialect(databricks=_statement(table, row, literal, "current_timestamp()"),
                        postgres=_statement(table, row, pg.literal, "now()"))
            for row in rows[table]]


def upgrade() -> None:
    rows = marketplace_rows()                            # read and checked once: a bad file stops here
    statements = [s for table in TABLES for s in _seed(rows, table)]
    if statements:
        run_sql(*statements)


def downgrade() -> None:
    # Seeded marketplace rows only (seed user, not the default agent), whatever the files say today.
    where = f"agent_id <> '{DEFAULT_AGENT_ID}' AND created_by = '{SEED_USER}'"
    run_sql(*[f"DELETE FROM {{mkt}}.{table} WHERE {where}" for table in reversed(TABLES)])
