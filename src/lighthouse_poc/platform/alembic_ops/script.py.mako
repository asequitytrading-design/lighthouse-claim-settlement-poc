"""${message}

Revision ID: ${up_revision}
Revises: ${down_revision | comma,n}
Create Date: ${create_date}

Operational store (ADR-048): Postgres only; {ops} is the store's schema. Re-runnable statements (IF NOT EXISTS /
IF EXISTS); downgrade undoes the structure. Never edit a revision once it is applied anywhere.
"""
from lighthouse_poc.platform.alembic_ops.sql import run_ops_sql

revision = ${repr(up_revision)}
down_revision = ${repr(down_revision)}
branch_labels = ${repr(branch_labels)}
depends_on = ${repr(depends_on)}


def upgrade() -> None:
    run_ops_sql(
        ${upgrades if upgrades else '"SELECT 1"'},
    )


def downgrade() -> None:
    run_ops_sql(
        ${downgrades if downgrades else '"SELECT 1"'},
    )
