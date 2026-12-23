"""model_notice: a provider's announcement that a model is deprecated or ends (MM1, docs/spec-model-management.md)

Revision ID: 0038_model_notice
Revises: 0037_job_limit
Create Date: 2026-12-23

One current row per model, slowly changing like ``model_catalog``: an edit closes the current row and opens the next,
withdrawing a notice closes its row, nothing is deleted. The table starts empty and nothing reads a notice but the
Catalog, so an environment behaves exactly as it did until a platform administrator records one.
"""
from lighthouse_poc.platform.migrations import run_sql

revision = "0038_model_notice"
down_revision = "0037_job_limit"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql(
        """CREATE TABLE IF NOT EXISTS {mkt}.model_notice (
        model_key STRING NOT NULL COMMENT 'model_catalog.model_key',
        kind STRING NOT NULL COMMENT 'deprecated: still answers, choose another; retiring: ends on cutoff_on',
        cutoff_on DATE COMMENT 'The day the model ends; required for retiring',
        replacement_key STRING COMMENT 'The model to move to, when the announcement names one',
        source STRING COMMENT 'Where it was announced: text or an https address',
        note STRING,
        edited_by STRING NOT NULL COMMENT 'Who saved this version: name or e-mail, as in model_catalog.edited_by',
        valid_from TIMESTAMP NOT NULL,
        valid_to TIMESTAMP,
        is_current BOOLEAN NOT NULL,
        CONSTRAINT model_notice_pk PRIMARY KEY (model_key, valid_from)
    ) COMMENT 'Lifecycle notices of models; SCD2, one current row per model (MM1)'
    TBLPROPERTIES ('delta.columnMapping.mode' = 'name')""")


def downgrade() -> None:
    run_sql("DROP TABLE IF EXISTS {mkt}.model_notice")
