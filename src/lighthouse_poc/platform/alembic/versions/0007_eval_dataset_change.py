"""Versions of evaluation datasets edited from the app (change notes)

Revision ID: 0007_eval_dataset_change
Revises: 0006_app_config
Create Date: 2026-11-29

UC evaluation datasets are Delta tables: every edit is already a table version (DESCRIBE HISTORY,
VERSION AS OF). Delta keeps no change note, so <mkt>.eval_dataset_change records one row per saved
change from the app: the logical dataset version (1, 2, ...), the Delta version it produced, the
content digest (what evaluation runs record as dataset_version), counts and the author's note.
Metadata only: no record content (inputs/expectations stay in the dataset table).
"""
from lighthouse_poc.platform.migrations import run_sql

revision = "0007_eval_dataset_change"
down_revision = "0006_app_config"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql("""CREATE TABLE IF NOT EXISTS {mkt}.eval_dataset_change (
        change_id STRING NOT NULL,
        dataset_name STRING NOT NULL COMMENT 'catalog.schema.<use case>_<name>',
        use_case_id STRING,
        dataset_version INT NOT NULL COMMENT 'Logical version shown in the app: 1, 2, ...',
        delta_version BIGINT COMMENT 'Delta table version after the change (VERSION AS OF)',
        content_digest STRING COMMENT 'MLflow dataset digest after the change; runs record digest:<8 chars>',
        change_note STRING NOT NULL,
        records_added INT, records_updated INT, records_removed INT, record_count INT,
        changed_by STRING, changed_at TIMESTAMP NOT NULL,
        CONSTRAINT eval_dataset_change_pk PRIMARY KEY (change_id)
    ) COMMENT 'Change notes of evaluation datasets edited from the app (metadata only, no record content)'
    TBLPROPERTIES ('delta.columnMapping.mode' = 'name', 'delta.enableChangeDataFeed' = 'true')""")


def downgrade() -> None:
    run_sql("DROP TABLE IF EXISTS {mkt}.eval_dataset_change")
