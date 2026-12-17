"""Use cases are retired, never deleted: ``use_case`` keeps SCD2 history like ``agent`` (ADR-037)

Revision ID: 0021_use_case_scd2
Revises: 0020_prompt_release
Create Date: 2026-12-17

``<mkt>.use_case`` gets ``is_active``, ``retired_at``, ``retired_by``, ``valid_from``, ``valid_to`` and
``is_current`` next to its ``status`` (active | paused | retired), ``created_at`` and ``updated_at``. A change
(settings, label, organization, retiring) copies the current row with its new values and closes the old one
(``lighthouse_poc.platform.scd2``). A use case of ``config/evals`` gets its first row when it is retired. The table
never had a primary key; none is added (readers take the row with ``is_current``).

Data migration in the same revision: every existing row becomes its own current version (``valid_from`` =
``created_at``); a row already ``retired`` gets ``is_active = FALSE`` and ``retired_at = updated_at``. Fills NULLs
only, so a re-run changes nothing. The downgrade keeps only the current rows and drops the columns.
"""
from lighthouse_poc.platform.migrations import column_exists, run_sql

revision = "0021_use_case_scd2"
down_revision = "0020_prompt_release"
branch_labels = None
depends_on = None

SCD2 = ("is_active BOOLEAN COMMENT 'FALSE once retired (ADR-037)'",
        "retired_at TIMESTAMP COMMENT 'When it was retired; NULL while active'",
        "retired_by STRING COMMENT 'Who retired it'",
        "valid_from TIMESTAMP COMMENT 'SCD2: this version of the row holds from'",
        "valid_to TIMESTAMP COMMENT 'SCD2: until (NULL = current)'",
        "is_current BOOLEAN COMMENT 'SCD2: the current version of the row'")


def upgrade() -> None:
    missing = [c for c in SCD2 if not column_exists("mkt", "use_case", c.split()[0])]
    if missing:
        run_sql(f"ALTER TABLE {{mkt}}.use_case ADD COLUMNS ({', '.join(missing)})")
    run_sql(
        "UPDATE {mkt}.use_case SET valid_from = created_at WHERE valid_from IS NULL",
        "UPDATE {mkt}.use_case SET is_current = TRUE WHERE is_current IS NULL",
        "UPDATE {mkt}.use_case SET is_active = CASE WHEN status = 'retired' THEN FALSE ELSE TRUE END WHERE is_active IS NULL",
        "UPDATE {mkt}.use_case SET retired_at = updated_at WHERE status = 'retired' AND retired_at IS NULL",
    )


def downgrade() -> None:
    run_sql(
        "DELETE FROM {mkt}.use_case WHERE is_current = FALSE",
        "ALTER TABLE {mkt}.use_case DROP COLUMNS IF EXISTS (is_active, retired_at, retired_by, valid_from, valid_to, is_current)",
    )
