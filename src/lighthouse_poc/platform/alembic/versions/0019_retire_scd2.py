"""Agents and prompts are retired, never deleted: their main tables keep SCD2 history (ADR-037)

Revision ID: 0019_retire_scd2
Revises: 0018_studio_use_case
Create Date: 2026-12-17

``<mkt>.agent`` (the agent) and ``<mkt>.org_resource`` (a prompt's, dataset's or scorer's organization and
owner) become slowly changing dimensions of type 2. Each gets ``is_active``, ``retired_at``, ``retired_by``,
``valid_from``, ``valid_to`` and ``is_current``; ``org_resource`` also ``status`` and ``updated_at`` (``agent``
has both already). A change copies the current row with its new values and closes the old one
(``lighthouse_poc.platform.scd2``); retiring sets ``status = 'retired'``, ``is_active = FALSE`` and ``retired_at``.
The primary keys add ``valid_from``: ``(agent_id, valid_from)`` and ``(resource_type, resource_name, valid_from)``.

Data migration in the same revision: every existing row becomes its own current version (``valid_from`` =
``created_at``); an agent already ``retired`` gets ``is_active = FALSE`` and ``retired_at = updated_at``; every
``org_resource`` row is ``active``. Fills NULLs only, so a re-run changes nothing. The downgrade keeps only
the current rows and restores the former keys and columns.
"""
from lighthouse_poc.platform.migrations import column_exists, per_dialect, run_sql

revision = "0019_retire_scd2"
down_revision = "0018_studio_use_case"
branch_labels = None
depends_on = None

SCD2 = ("is_active BOOLEAN COMMENT 'FALSE once retired (ADR-037)'",
        "retired_at TIMESTAMP COMMENT 'When it was retired; NULL while active'",
        "retired_by STRING COMMENT 'Who retired it'",
        "valid_from TIMESTAMP COMMENT 'SCD2: this version of the row holds from'",
        "valid_to TIMESTAMP COMMENT 'SCD2: until (NULL = current)'",
        "is_current BOOLEAN COMMENT 'SCD2: the current version of the row'")
ORG_RESOURCE_EXTRA = ("status STRING COMMENT 'active | retired'",
                      "updated_at TIMESTAMP COMMENT 'Last change'")
KEYS = {"agent": ("agent_pk", "agent_id"), "org_resource": ("org_resource_pk", "resource_type, resource_name")}


def _add(table: str, columns) -> None:
    missing = [c for c in columns if not column_exists("mkt", table, c.split()[0])]
    if missing:
        run_sql(f"ALTER TABLE {{mkt}}.{table} ADD COLUMNS ({', '.join(missing)})")


def _key(table: str, columns: str):
    """Drop and add again: re-runnable. Databricks keys are informational, Postgres enforces them."""
    name, _ = KEYS[table]
    statements = [f"ALTER TABLE {{mkt}}.{table} DROP CONSTRAINT IF EXISTS {name}",
                  *(f"ALTER TABLE {{mkt}}.{table} ALTER COLUMN {c.strip()} SET NOT NULL" for c in columns.split(",")),
                  f"ALTER TABLE {{mkt}}.{table} ADD CONSTRAINT {name} PRIMARY KEY ({columns})"]
    return per_dialect("primary key change", databricks=statements, postgres=statements)


def upgrade() -> None:
    _add("agent", SCD2)
    _add("org_resource", ORG_RESOURCE_EXTRA + SCD2)
    run_sql(
        "UPDATE {mkt}.agent SET valid_from = created_at WHERE valid_from IS NULL",
        "UPDATE {mkt}.agent SET is_current = TRUE WHERE is_current IS NULL",
        "UPDATE {mkt}.agent SET is_active = CASE WHEN status = 'retired' THEN FALSE ELSE TRUE END WHERE is_active IS NULL",
        "UPDATE {mkt}.agent SET retired_at = updated_at WHERE status = 'retired' AND retired_at IS NULL",
        "UPDATE {mkt}.org_resource SET status = 'active' WHERE status IS NULL",
        "UPDATE {mkt}.org_resource SET updated_at = created_at WHERE updated_at IS NULL",
        "UPDATE {mkt}.org_resource SET valid_from = created_at WHERE valid_from IS NULL",
        "UPDATE {mkt}.org_resource SET is_current = TRUE WHERE is_current IS NULL",
        "UPDATE {mkt}.org_resource SET is_active = TRUE WHERE is_active IS NULL",
        _key("agent", "agent_id, valid_from"),
        _key("org_resource", "resource_type, resource_name, valid_from"),
    )


def downgrade() -> None:
    run_sql(
        "DELETE FROM {mkt}.agent WHERE is_current = FALSE",
        "DELETE FROM {mkt}.org_resource WHERE is_current = FALSE",
        _key("agent", "agent_id"),
        _key("org_resource", "resource_type, resource_name"),
        "ALTER TABLE {mkt}.agent DROP COLUMNS IF EXISTS (is_active, retired_at, retired_by, valid_from, valid_to, is_current)",
        "ALTER TABLE {mkt}.org_resource DROP COLUMNS IF EXISTS "
        "(status, updated_at, is_active, retired_at, retired_by, valid_from, valid_to, is_current)",
    )
