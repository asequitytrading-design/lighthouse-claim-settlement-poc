"""Own snapshots of evaluation dataset versions (DatasetStore port, R13 step 1)

Revision ID: 0008_eval_dataset_snapshot
Revises: 0007_eval_dataset_change
Create Date: 2026-11-30

Dataset versions were read back with Delta time travel (DESCRIBE HISTORY, VERSION AS OF): a
vendor-only capability with limited retention (VACUUM removes old versions). ADR-021 rule 3: a data
feature stores what it needs in our own tables. Every version saved from the app now writes the
full record set of that version here (one row per record), so "show version N" and "compare vN with
vM" are plain SELECTs on any warehouse. Versions saved before this revision keep working through
Delta time travel on Databricks (capability-checked).

Content: synthetic evaluation records (inputs, expectations, tags) as JSON text, the same content
the dataset table holds. Not an observability table: no prompt/response text of model calls.
"""
from lighthouse_poc.platform.migrations import run_sql

revision = "0008_eval_dataset_snapshot"
down_revision = "0007_eval_dataset_change"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql("""CREATE TABLE IF NOT EXISTS {mkt}.eval_dataset_snapshot (
        dataset_name STRING NOT NULL COMMENT 'catalog.schema.<use case>_<name>',
        dataset_version INT NOT NULL COMMENT 'Logical version (eval_dataset_change.dataset_version)',
        record_key STRING NOT NULL COMMENT 'tags.case_id, else a hash of the inputs',
        dataset_record_id STRING,
        inputs_json STRING NOT NULL,
        expectations_json STRING,
        tags_json STRING,
        captured_at TIMESTAMP NOT NULL,
        CONSTRAINT eval_dataset_snapshot_pk PRIMARY KEY (dataset_name, dataset_version, record_key)
    ) COMMENT 'Record content of each evaluation dataset version saved from the app (synthetic data only)'
    TBLPROPERTIES ('delta.columnMapping.mode' = 'name')""")


def downgrade() -> None:
    run_sql("DROP TABLE IF EXISTS {mkt}.eval_dataset_snapshot")
