"""A use case is an MLflow experiment (ADR-030, US2)

Revision ID: 0012_use_case_experiment
Revises: 0011_org_self_approval
Create Date: 2026-12-15

New columns on ``<mkt>.use_case``: the experiment it stands for, whether it is managed (belongs to an
organization as a use case; false = only labelled), its label, and the settings later items fill
(variables, output fields, built-in gate settings: US4).

No data migration: a revision cannot ask MLflow which experiments exist. Use cases of config/evals find
their experiment by name at run time (``tracking.use_case_experiment``); other experiments are linked
when an administrator labels or assigns them.
"""
from lighthouse_poc.platform.migrations import column_exists, run_sql

revision = "0012_use_case_experiment"
down_revision = "0011_org_self_approval"
branch_labels = None
depends_on = None

NEW_COLUMNS = (
    "experiment_id STRING COMMENT 'MLflow experiment of the use case (ADR-030)'",
    "managed BOOLEAN COMMENT 'true: a use case of its organization; false: an experiment that is only labelled'",
    "label STRING COMMENT 'Display label given by an administrator'",
    "variables STRING COMMENT 'JSON list: input variables'",
    "output_fields STRING COMMENT 'JSON list: fields the output must have'",
    "gate_settings STRING COMMENT 'JSON: settings of the built-in gates'",
)


def upgrade() -> None:
    for column in NEW_COLUMNS:
        if not column_exists("mkt", "use_case", column.split()[0]):
            run_sql(f"ALTER TABLE {{mkt}}.use_case ADD COLUMNS ({column})")


def downgrade() -> None:
    for column in reversed(NEW_COLUMNS):
        run_sql(f"ALTER TABLE {{mkt}}.use_case DROP COLUMNS IF EXISTS ({column.split()[0]})")
