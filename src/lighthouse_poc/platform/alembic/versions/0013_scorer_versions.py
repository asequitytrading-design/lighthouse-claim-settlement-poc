"""Scorers and their versions; the files live in the ScorerStore (ADR-030, US3)

Revision ID: 0013_scorer_versions
Revises: 0012_use_case_experiment
Create Date: 2026-12-15

New tables in the marketplace schema:
  scorer          one per organization, use case and name (the ID is made of the three)
  scorer_version  where the file is (a key relative to ``platform.scorer_root``), its SHA-256, status,
                  author and decision

No data migration: the built-in gates and the scorers of config/evals stay in code and configuration.
"""
from lighthouse_poc.platform.migrations import run_sql

revision = "0013_scorer_versions"
down_revision = "0012_use_case_experiment"
branch_labels = None
depends_on = None

DELTA = "TBLPROPERTIES ('delta.columnMapping.mode' = 'name')"


def upgrade() -> None:
    run_sql(
        """CREATE TABLE IF NOT EXISTS {mkt}.scorer (
        scorer_id STRING NOT NULL COMMENT '<org_id>/<use_case_id>/<name>',
        org_id STRING NOT NULL,
        use_case_id STRING NOT NULL,
        name STRING NOT NULL,
        kind STRING NOT NULL COMMENT 'rubric | judge',
        owner_principal_id STRING,
        created_at TIMESTAMP NOT NULL,
        CONSTRAINT scorer_pk PRIMARY KEY (scorer_id)
    ) COMMENT 'Declarative scorers of a use case (ADR-030)'
    """ + DELTA,
        """CREATE TABLE IF NOT EXISTS {mkt}.scorer_version (
        scorer_id STRING NOT NULL,
        version INT NOT NULL,
        org_id STRING NOT NULL,
        storage_key STRING NOT NULL COMMENT 'File in the scorer store, relative to its root; never overwritten',
        sha256 STRING NOT NULL COMMENT 'Of the file as saved; checked on every read',
        format_version STRING NOT NULL COMMENT 'lighthouse.scorer/v1',
        status STRING NOT NULL COMMENT 'draft | approved | rejected | retired',
        author_principal_id STRING,
        ai_drafted BOOLEAN NOT NULL,
        mlflow_scorer_name STRING COMMENT 'Registered judge in the experiment, once approved',
        mlflow_scorer_version INT,
        decided_by STRING COMMENT 'principal.principal_id of the reviewer',
        decided_at TIMESTAMP,
        self_approved BOOLEAN,
        change_note STRING,
        created_at TIMESTAMP NOT NULL,
        CONSTRAINT scorer_version_pk PRIMARY KEY (scorer_id, version)
    ) COMMENT 'Versions of scorers: file reference, hash, author and decision (ADR-030)'
    """ + DELTA)


def downgrade() -> None:
    run_sql("DROP TABLE IF EXISTS {mkt}.scorer_version", "DROP TABLE IF EXISTS {mkt}.scorer")
