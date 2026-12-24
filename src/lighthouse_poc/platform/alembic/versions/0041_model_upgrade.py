"""model_upgrade and model_upgrade_item: replacing a model, evaluated side by side (MM3, docs/spec-model-management.md, ADR-055)

Revision ID: 0041_model_upgrade
Revises: 0040_model_assessment
Create Date: 2026-12-24

``model_upgrade`` is one organization's replacement of one model by another (at most one open per organization and model);
``model_upgrade_item`` is one prompt of it: the published version, golden set, scorers and judge that were fixed when it
started, the two evaluation jobs and their runs (the current model and the replacement), and what MM5 adds later: the
decision of the prompt's reviewers and the switch of its agents. Rows change in place (status, jobs, runs): the history that
matters is in the evaluation runs themselves. People are principal IDs. No prompt or answer text is stored.

Both tables start empty and nothing reads them until a developer starts an upgrade. Re-runnable: ``IF NOT EXISTS``.
"""
from lighthouse_poc.platform.migrations import per_dialect, run_sql

revision = "0041_model_upgrade"
down_revision = "0040_model_assessment"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql(
        """CREATE TABLE IF NOT EXISTS {mkt}.model_upgrade (
        upgrade_id STRING NOT NULL,
        org_id STRING NOT NULL COMMENT 'The organization the upgrade belongs to: its prompts, golden sets and agents',
        model_key STRING NOT NULL COMMENT 'The model that is replaced',
        replacement_key STRING NOT NULL COMMENT 'The model that replaces it',
        status STRING NOT NULL COMMENT 'open | done | cancelled',
        started_by STRING NOT NULL COMMENT 'Principal ID',
        started_at TIMESTAMP NOT NULL,
        closed_by STRING COMMENT 'Principal ID',
        closed_at TIMESTAMP,
        CONSTRAINT model_upgrade_pk PRIMARY KEY (upgrade_id)
    ) COMMENT 'One organization replaces one model by another (MM3)'
    TBLPROPERTIES ('delta.columnMapping.mode' = 'name')""")
    run_sql(
        """CREATE TABLE IF NOT EXISTS {mkt}.model_upgrade_item (
        upgrade_id STRING NOT NULL,
        prompt_name STRING NOT NULL,
        prompt_version STRING NOT NULL COMMENT 'The published version that was evaluated',
        use_case_id STRING,
        dataset_name STRING COMMENT 'The golden dataset; empty: the use case seed file',
        dataset_version STRING COMMENT 'digest:<8> of its records when the upgrade started',
        scorer_version STRING COMMENT 'The evaluation spec or configuration version',
        judge_model_key STRING,
        baseline_job_id STRING COMMENT 'The evaluation job of the current model',
        baseline_run_id STRING,
        candidate_job_id STRING COMMENT 'The evaluation job of the replacement',
        candidate_run_id STRING,
        decision STRING COMMENT 'approved | rejected; written by MM5, empty until then',
        decided_by STRING,
        decided_at TIMESTAMP,
        rationale STRING,
        self_approved BOOLEAN,
        switched_at TIMESTAMP,
        switched_by STRING,
        rolled_back_at TIMESTAMP,
        rolled_back_by STRING,
        agents STRING COMMENT 'JSON: per agent its ID, previous model or null, and the version the switch made (MM5)',
        CONSTRAINT model_upgrade_item_pk PRIMARY KEY (upgrade_id, prompt_name)
    ) COMMENT 'One prompt of an upgrade: what was evaluated, the two jobs and runs (MM3)'
    TBLPROPERTIES ('delta.columnMapping.mode' = 'name')""")
    run_sql(
        per_dialect(
            "Delta has no unique index: there one open upgrade per organization and model is kept by the insert itself and "
            "by Delta's refusal of a write that races another (DELTA_CONCURRENT_APPEND)",
            postgres="CREATE UNIQUE INDEX IF NOT EXISTS model_upgrade_one_open ON {mkt}.model_upgrade (org_id, model_key) "
            "WHERE status = 'open'",
            databricks=None,
        )
    )


def downgrade() -> None:
    run_sql("DROP TABLE IF EXISTS {mkt}.model_upgrade_item")
    run_sql("DROP TABLE IF EXISTS {mkt}.model_upgrade")
