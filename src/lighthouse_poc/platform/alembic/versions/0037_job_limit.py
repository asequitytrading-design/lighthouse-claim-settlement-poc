"""job_limit: background-job limits set by superadmins in the app (ADR-051, item X-68)

Revision ID: 0037_job_limit
Revises: 0035_people
Create Date: 2026-12-22

One row per job kind, plus the row ``*`` for every kind. An empty value, or no row, means the deployment's profile
(section ``jobs`` and ``worker.max_concurrent``) as before; nothing is copied, so an environment behaves exactly as it
did until someone saves a limit. Revision 0036 is reserved on the Work board for PF8 and not merged; this revision
follows 0035 and the one merged second renumbers.
"""
from lighthouse_poc.platform.migrations import run_sql

revision = "0037_job_limit"
down_revision = "0035_people"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql(
        """CREATE TABLE IF NOT EXISTS {mkt}.job_limit (
        kind STRING NOT NULL COMMENT 'Job kind (platform.doctor, playground.run, ...); * for every kind',
        per_person INT COMMENT 'Jobs of this kind running at once for one person; empty: the profile',
        per_org INT COMMENT 'Jobs of this kind running at once in one organization; empty: the profile',
        queued_per_person INT COMMENT 'Jobs of this kind one person may have waiting; empty: the profile',
        max_concurrent INT COMMENT 'Row * only: jobs one worker runs at once, from its next start; empty: the profile',
        updated_by STRING NOT NULL COMMENT 'principal.principal_id (FK)',
        updated_at TIMESTAMP NOT NULL,
        CONSTRAINT job_limit_pk PRIMARY KEY (kind)
    ) COMMENT 'Background-job limits set in the app; no row or an empty value: the profile (ADR-051)'
    TBLPROPERTIES ('delta.columnMapping.mode' = 'name')""")


def downgrade() -> None:
    run_sql("DROP TABLE IF EXISTS {mkt}.job_limit")
