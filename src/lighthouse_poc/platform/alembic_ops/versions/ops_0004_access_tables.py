"""access tables: who may do what, on Lakebase next to the jobs (item PF8, ADR-047)

Revision ID: ops_0004
Revises: ops_0003
Create Date: 2026-12-25

The seven tables the access store reads and writes on every request move here from the platform store when the profile
says ``access.store: ops``: ``organization``, ``principal``, ``principal_identity``, ``role_binding``,
``idp_group_mapping``, ``auth_session`` and ``access_audit``. They have the shape the platform chain gave them at
revision 0035 (0010 created them, 0011 added ``organization.self_approval``, 0034 ``organization.name_key`` and 0035
``principal.email_key``), written for Postgres: real timestamps and two indexes that keep the lists a person reads in
one index scan (a person's bindings and sessions, the newest audit lines).

The tables start empty. Rows come from ``lighthouse access store move`` (a copy that checks every row arrived and
leaves the source as it was), never from this revision: a revision cannot reach the platform store, which may be a
warehouse. ``org_resource`` and ``resource_share`` stay where they are (prompts, datasets and use cases read them).

Nothing here is a foreign key: like the platform tables, the relations are logical keys (``lighthouse_poc.access.store``),
so a person's rows can be written in any order and the move can run table by table.
"""
from lighthouse_poc.platform.alembic_ops.sql import run_ops_sql

revision = "ops_0004"
down_revision = "ops_0003"
branch_labels = None
depends_on = None

TABLES = (
    "access_audit",
    "auth_session",
    "idp_group_mapping",
    "role_binding",
    "principal_identity",
    "principal",
    "organization",
)


def upgrade() -> None:
    run_ops_sql(
        """CREATE TABLE IF NOT EXISTS {ops}.organization (
    org_id TEXT PRIMARY KEY,
    slug TEXT NOT NULL,
    name TEXT NOT NULL,
    status TEXT NOT NULL,
    created_by TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL,
    self_approval TEXT,
    name_key TEXT
)""",
        "CREATE UNIQUE INDEX IF NOT EXISTS organization_name_key_uq ON {ops}.organization (name_key)",
        """CREATE TABLE IF NOT EXISTS {ops}.principal (
    principal_id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    email TEXT,
    display_name TEXT,
    status TEXT NOT NULL,
    home_org_id TEXT,
    owner_principal_id TEXT,
    created_at TIMESTAMPTZ NOT NULL,
    last_sign_in_at TIMESTAMPTZ,
    email_key TEXT
)""",
        "CREATE UNIQUE INDEX IF NOT EXISTS principal_email_key_uq ON {ops}.principal (email_key) "
        "WHERE email_key IS NOT NULL",
        """CREATE TABLE IF NOT EXISTS {ops}.principal_identity (
    issuer TEXT NOT NULL,
    subject TEXT NOT NULL,
    principal_id TEXT NOT NULL,
    provider TEXT NOT NULL,
    first_seen_at TIMESTAMPTZ NOT NULL,
    last_seen_at TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (issuer, subject)
)""",
        """CREATE TABLE IF NOT EXISTS {ops}.role_binding (
    binding_id TEXT PRIMARY KEY,
    principal_id TEXT NOT NULL,
    role TEXT NOT NULL,
    scope_type TEXT NOT NULL,
    scope_id TEXT,
    source TEXT NOT NULL,
    granted_by TEXT NOT NULL,
    granted_at TIMESTAMPTZ NOT NULL,
    expires_at TIMESTAMPTZ,
    revoked_at TIMESTAMPTZ,
    revoked_by TEXT
)""",
        "CREATE INDEX IF NOT EXISTS role_binding_principal ON {ops}.role_binding (principal_id) "
        "WHERE revoked_at IS NULL",
        """CREATE TABLE IF NOT EXISTS {ops}.idp_group_mapping (
    mapping_id TEXT PRIMARY KEY,
    issuer TEXT NOT NULL,
    idp_group TEXT NOT NULL,
    org_id TEXT,
    role TEXT NOT NULL,
    created_by TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL
)""",
        """CREATE TABLE IF NOT EXISTS {ops}.auth_session (
    session_hash TEXT PRIMARY KEY,
    principal_id TEXT NOT NULL,
    active_org_id TEXT,
    provider TEXT NOT NULL,
    issued_at TIMESTAMPTZ NOT NULL,
    last_seen_at TIMESTAMPTZ NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL,
    revoked_at TIMESTAMPTZ
)""",
        "CREATE INDEX IF NOT EXISTS auth_session_principal ON {ops}.auth_session (principal_id) "
        "WHERE revoked_at IS NULL",
        """CREATE TABLE IF NOT EXISTS {ops}.access_audit (
    event_id TEXT PRIMARY KEY,
    occurred_at TIMESTAMPTZ NOT NULL,
    actor_principal_id TEXT,
    action TEXT NOT NULL,
    org_id TEXT,
    target_type TEXT,
    target_id TEXT,
    outcome TEXT NOT NULL,
    reason TEXT,
    request_id TEXT
)""",
        "CREATE INDEX IF NOT EXISTS access_audit_occurred ON {ops}.access_audit (occurred_at DESC)",
    )


def downgrade() -> None:
    run_ops_sql(*(f"DROP TABLE IF EXISTS {{ops}}.{table}" for table in TABLES))
