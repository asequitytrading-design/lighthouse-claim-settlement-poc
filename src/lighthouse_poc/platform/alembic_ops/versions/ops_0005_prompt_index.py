"""prompt index: prompts, their versions and experiments kept in Postgres for drawing pages (item PF12, ADR-063)

Revision ID: ops_0005
Revises: ops_0004
Create Date: 2026-12-26

MLflow stays the source of truth for prompts and experiments (PD-9). These tables are an index of what a listing page
draws, so that a page reads Postgres and not one MLflow call per prompt (PD-8). They hold **no prompt text** (PD-10):
a version's template is read live from MLflow when a prompt is opened; here are its status, aliases, tags, change note,
author, review record, retirement, the *names* of its variables, and when it was made.

``digest`` is a hash of what a read derived (summary, tags and the version rows, never a template): the check compares it
with the next read to count a change made directly in MLflow (the KPI *Index differences*).

``read_at`` is when MLflow was read for the row. A row is replaced only by a read that started later than the one that
wrote it, so two readers at once end with the newer (``PostgresPromptIndex.replace_*``).

``index_state`` has two kinds of rows. ``kind`` ``prompts`` and ``experiments`` (``key`` empty): the last complete check
of that kind (``checked_at``, ``result`` ok or failed, ``error_type``, never its text). ``kind`` ``mark`` (``key`` the
prompt's name): a change in MLflow is being made or was not read back yet (``marked_at``); the regular check reads that
prompt again and clears the mark only when its read started after the mark.

Nothing here is a foreign key: a prompt's versions are replaced together, and a prompt that left MLflow is removed after
a complete listing only (``PromptIndexer``).
"""
from lighthouse_poc.platform.alembic_ops.sql import run_ops_sql

revision = "ops_0005"
down_revision = "ops_0004"
branch_labels = None
depends_on = None

TABLES = ("index_state", "experiment_index", "prompt_version_index", "prompt_index")


def upgrade() -> None:
    run_ops_sql(
        """CREATE TABLE IF NOT EXISTS {ops}.prompt_index (
    name TEXT PRIMARY KEY,
    short_name TEXT NOT NULL,
    tags JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_by TEXT,
    versions INTEGER NOT NULL DEFAULT 0,
    latest_version TEXT,
    published_version TEXT,
    updated_at TIMESTAMPTZ,
    retired BOOLEAN NOT NULL DEFAULT FALSE,
    digest TEXT NOT NULL DEFAULT '',
    read_at TIMESTAMPTZ NOT NULL
)""",
        "CREATE INDEX IF NOT EXISTS prompt_index_short_name ON {ops}.prompt_index (short_name)",
        """CREATE TABLE IF NOT EXISTS {ops}.prompt_version_index (
    name TEXT NOT NULL,
    version TEXT NOT NULL,
    status TEXT NOT NULL,
    aliases TEXT[] NOT NULL DEFAULT '{}',
    tags JSONB NOT NULL DEFAULT '{}'::jsonb,
    change_note TEXT,
    author TEXT,
    review JSONB,
    retired JSONB,
    variables TEXT[] NOT NULL DEFAULT '{}',
    is_chat BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ,
    read_at TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (name, version)
)""",
        "CREATE INDEX IF NOT EXISTS prompt_version_status ON {ops}.prompt_version_index (status, created_at DESC)",
        """CREATE TABLE IF NOT EXISTS {ops}.experiment_index (
    experiment_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    tags JSONB NOT NULL DEFAULT '{}'::jsonb,
    updated_at TIMESTAMPTZ,
    read_at TIMESTAMPTZ NOT NULL
)""",
        """CREATE TABLE IF NOT EXISTS {ops}.index_state (
    kind TEXT NOT NULL,
    key TEXT NOT NULL DEFAULT '',
    checked_at TIMESTAMPTZ,
    result TEXT,
    error_type TEXT,
    marked_at TIMESTAMPTZ,
    PRIMARY KEY (kind, key)
)""",
    )


def downgrade() -> None:
    run_ops_sql(*(f"DROP TABLE IF EXISTS {{ops}}.{table}" for table in TABLES))
