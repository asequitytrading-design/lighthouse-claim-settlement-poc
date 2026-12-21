"""job and job_event: the product view of background work (item Q1, ADR-048, spec-async-jobs QD-3)

Revision ID: ops_0001
Revises:
Create Date: 2026-12-21

``job`` is one row per long action: what kind, who asked and in which organization, the resource it concerns, its
status, progress, the catalogued notice when it failed, and a result reference or a small result. The API and the
Activity page read only these tables; PgQueuer's queue tables (prefix ``lh_``, same schema) are the engine behind the
``JobQueue`` port, and ``queue_job_id`` links a row to its queue entry for cancel. No prompt or response text is stored
here: payloads travel in the queue entry only.

``dedupe_key`` is unique per kind and also covers finished jobs (QD-4: the same request twice returns the first job);
PgQueuer's own dedupe holds only while a job is queued or picked.

``org_id`` and ``principal_id`` are nullable on purpose: jobs a person asks for carry both (QD-5, checked by the job
service, Q2), while system jobs such as worker schedules (Q10) have neither. ``updated_at`` has no trigger: every
writer sets it (Q2's job service is the only writer).
"""
from lighthouse_poc.platform.alembic_ops.sql import run_ops_sql

revision = "ops_0001"
down_revision = None
branch_labels = None
depends_on = None

STATUSES = "'queued', 'running', 'succeeded', 'failed', 'cancelled'"


def upgrade() -> None:
    run_ops_sql(
        f"""CREATE TABLE IF NOT EXISTS {{ops}}.job (
    job_id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    payload_version INTEGER NOT NULL DEFAULT 1,
    org_id TEXT,
    principal_id TEXT,
    resource_type TEXT,
    resource_id TEXT,
    status TEXT NOT NULL DEFAULT 'queued' CONSTRAINT job_status_known CHECK (status IN ({STATUSES})),
    progress DOUBLE PRECISION CONSTRAINT job_progress_fraction CHECK (progress IS NULL OR progress BETWEEN 0 AND 1),
    message TEXT,
    attempts INTEGER NOT NULL DEFAULT 0,
    notice_code TEXT,
    result_ref TEXT,
    result JSONB,
    dedupe_key TEXT,
    queue_job_id BIGINT,
    cancel_requested BOOLEAN NOT NULL DEFAULT FALSE,
    queued_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    started_at TIMESTAMPTZ,
    finished_at TIMESTAMPTZ,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
)""",
        "CREATE UNIQUE INDEX IF NOT EXISTS job_dedupe ON {ops}.job (kind, dedupe_key) WHERE dedupe_key IS NOT NULL",
        "CREATE INDEX IF NOT EXISTS job_org_queued ON {ops}.job (org_id, queued_at DESC)",
        "CREATE INDEX IF NOT EXISTS job_principal_queued ON {ops}.job (principal_id, queued_at DESC)",
        "CREATE INDEX IF NOT EXISTS job_open ON {ops}.job (kind, queued_at) WHERE status IN ('queued', 'running')",
        """CREATE TABLE IF NOT EXISTS {ops}.job_event (
    job_id TEXT NOT NULL REFERENCES {ops}.job (job_id) ON DELETE CASCADE,
    seq INTEGER NOT NULL,
    at TIMESTAMPTZ NOT NULL DEFAULT now(),
    kind TEXT NOT NULL,
    progress DOUBLE PRECISION,
    message TEXT,
    PRIMARY KEY (job_id, seq)
)""",
    )


def downgrade() -> None:
    run_ops_sql(
        "DROP TABLE IF EXISTS {ops}.job_event",
        "DROP TABLE IF EXISTS {ops}.job",
    )
