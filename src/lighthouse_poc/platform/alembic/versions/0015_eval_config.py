"""Evaluation configurations, and which one a run followed (ADR-030, US5)

Revision ID: 0015_eval_config
Revises: 0014_scorer_review
Create Date: 2026-12-15

``<mkt>.eval_config``: one row per saved selection (dataset version, scorer versions, prompts, models, scoring
rules). Rows are never changed, only archived. ``<obs>.eval_run`` gains ``config_id`` and ``scorers``; both stay
NULL for runs without a configuration. Identifiers, versions and digests only, no prompt text and no records.
"""
from lighthouse_poc.platform.migrations import column_exists, run_sql

revision = "0015_eval_config"
down_revision = "0014_scorer_review"
branch_labels = None
depends_on = None

RUN_COLUMNS = (
    "config_id STRING COMMENT 'eval_config the run followed (NULL: none)'",
    "scorers STRING COMMENT 'JSON: the scorers the configuration chose, with versions'",
)


def upgrade() -> None:
    run_sql(
        """CREATE TABLE IF NOT EXISTS {mkt}.eval_config (
        config_id STRING NOT NULL,
        org_id STRING NOT NULL,
        use_case_id STRING NOT NULL,
        name STRING NOT NULL,
        prompt_name STRING NOT NULL,
        prompts STRING NOT NULL COMMENT 'JSON: version numbers, latest or @champion',
        models STRING NOT NULL COMMENT 'JSON: logical model names',
        judge_model STRING NOT NULL COMMENT 'Logical model name',
        dataset_name STRING NOT NULL COMMENT 'golden:<use case> (seed file) or the full dataset name',
        dataset_version STRING NOT NULL,
        dataset_digest STRING NOT NULL COMMENT 'SHA-256 of the records; a run stops when they differ',
        scorers STRING NOT NULL COMMENT 'JSON: chosen scorers with version and file hash; gates are always added',
        base_version STRING NOT NULL COMMENT 'Version of the gates: the evaluation spec or the use case settings',
        rubric_weight DOUBLE NOT NULL,
        judge_weight DOUBLE NOT NULL,
        pass_threshold DOUBLE NOT NULL,
        created_by STRING COMMENT 'principal.principal_id',
        created_at TIMESTAMP NOT NULL,
        archived_by STRING COMMENT 'principal.principal_id',
        archived_at TIMESTAMP,
        CONSTRAINT eval_config_pk PRIMARY KEY (config_id)
    ) COMMENT 'Saved evaluation selections; never changed, only archived (ADR-030)'
    TBLPROPERTIES ('delta.columnMapping.mode' = 'name')""")
    for column in RUN_COLUMNS:
        if not column_exists("obs", "eval_run", column.split()[0]):
            run_sql(f"ALTER TABLE {{obs}}.eval_run ADD COLUMNS ({column})")


def downgrade() -> None:
    for column in reversed(RUN_COLUMNS):
        run_sql(f"ALTER TABLE {{obs}}.eval_run DROP COLUMNS IF EXISTS ({column.split()[0]})")
    run_sql("DROP TABLE IF EXISTS {mkt}.eval_config")
