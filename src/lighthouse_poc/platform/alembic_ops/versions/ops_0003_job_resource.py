"""job_resource: find the jobs of one resource (a prompt, an evaluation run) quickly (item Q6, spec-async-jobs)

Revision ID: ops_0003
Revises: ops_0002
Create Date: 2026-12-22

Evaluations run as jobs (Q6): the registry asks whether a prompt version has an evaluation queued or running before it
retires or deletes it, and the results page reads a run's traces from the newest ``eval.traces`` job of that run. Both
look jobs up by ``resource_type`` and ``resource_id``; this index makes that one index scan.

Since Q6 one kind keeps text in ``result``: ``eval.traces`` holds a run's traces (each case's request, response and
assessments) for the results page, readable only by people who may see the prompt, and cleared after the kind's
``keep_result_days`` (30) by the worker's ``jobs.clear_results`` schedule. Payloads still travel only in the queue entry.
"""
from lighthouse_poc.platform.alembic_ops.sql import run_ops_sql

revision = "ops_0003"
down_revision = "ops_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_ops_sql(
        "CREATE INDEX IF NOT EXISTS job_resource ON {ops}.job (resource_type, resource_id, kind, queued_at DESC) "
        "WHERE resource_id IS NOT NULL",
    )


def downgrade() -> None:
    run_ops_sql("DROP INDEX IF EXISTS {ops}.job_resource")
