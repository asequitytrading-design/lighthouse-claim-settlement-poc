"""Result of a scorer version's check, and the reviewer's note (ADR-030, US4)

Revision ID: 0014_scorer_review
Revises: 0013_scorer_versions
Create Date: 2026-12-15

New columns on ``<mkt>.scorer_version``. The check runs the scorer on the examples in its file; approval
needs a passing one. Only counts and example numbers are kept, never what a model wrote.
"""
from lighthouse_poc.platform.migrations import column_exists, run_sql

revision = "0014_scorer_review"
down_revision = "0013_scorer_versions"
branch_labels = None
depends_on = None

NEW_COLUMNS = (
    "check_status STRING COMMENT 'passed | failed (NULL: not checked)'",
    "check_summary STRING COMMENT 'Counts and example numbers; no model text'",
    "check_model STRING COMMENT 'Judge model (logical name); empty for rubric criteria'",
    "checked_at TIMESTAMP",
    "decision_note STRING COMMENT 'Why the reviewer decided so'",
)


def upgrade() -> None:
    for column in NEW_COLUMNS:
        if not column_exists("mkt", "scorer_version", column.split()[0]):
            run_sql(f"ALTER TABLE {{mkt}}.scorer_version ADD COLUMNS ({column})")


def downgrade() -> None:
    for column in reversed(NEW_COLUMNS):
        run_sql(f"ALTER TABLE {{mkt}}.scorer_version DROP COLUMNS IF EXISTS ({column.split()[0]})")
