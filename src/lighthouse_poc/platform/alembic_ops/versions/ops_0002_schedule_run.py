"""schedule_run: one row per worker schedule, so exactly one worker runs each round (item Q10, spec-async-jobs)

Revision ID: ops_0002
Revises: ops_0001
Create Date: 2026-12-21

Worker schedules (the gateway check, Kong usage collection) run every few seconds to minutes, finer than PgQueuer's
cron schedules allow (one minute). Each worker keeps its own timer; before a round it claims the schedule with one
``UPDATE ... WHERE last_started < now() - every`` on this row, so however many workers run, one does the round. The
row also tells the Doctor when a schedule last ran and how it ended (``last_status``: ``ok`` or the error's type,
never its text).
"""
from lighthouse_poc.platform.alembic_ops.sql import run_ops_sql

revision = "ops_0002"
down_revision = "ops_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_ops_sql(
        """CREATE TABLE IF NOT EXISTS {ops}.schedule_run (
    name TEXT PRIMARY KEY,
    last_started TIMESTAMPTZ,
    last_finished TIMESTAMPTZ,
    last_status TEXT,
    runs BIGINT NOT NULL DEFAULT 0
)""",
    )


def downgrade() -> None:
    run_ops_sql("DROP TABLE IF EXISTS {ops}.schedule_run")
