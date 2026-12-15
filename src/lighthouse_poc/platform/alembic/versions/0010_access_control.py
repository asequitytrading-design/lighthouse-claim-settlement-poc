"""Access control: organizations, principals, role bindings, group mappings, sessions, audit (ADR-028)

Revision ID: 0010_access_control
Revises: 0009_agent_registry
Create Date: 2026-12-14

New tables in the marketplace schema (docs/spec-access-control.md, item AC2):
  organization        business units of the enterprise; AgenticPlatform holds everything that exists
  principal           people (signed in through the identity provider) and service identities
  principal_identity  issuer + subject of the identity provider -> principal (never keyed on e-mail)
  role_binding        role held at a scope (platform, an org, or one shared resource), with expiry
  idp_group_mapping   identity-provider group -> role in an org (or at platform scope)
  org_resource        org and owner of resources kept outside these tables (prompts, datasets)
  auth_session        server-side sign-in sessions (hash of the cookie's opaque ID only)
  access_audit        sign-ins, grants, revokes, org changes, privileged and denied actions

New columns: ``org_id`` on use_case, agent, agent_version, release_decision, eval_dataset_change,
eval_run, model_invocation and gateway_usage; owners on use_case and agent; author and reviewer
principal on release_decision; ``started_by`` on eval_run; ``principal_id`` on model_invocation.
Relationships are logical keys (lighthouse_poc.access.store).

Data migration in the same revision: the organization AgenticPlatform is inserted when missing; every
existing row gets ``org_id = 'agenticplatform'``; prompts and datasets named in decisions, runs and
dataset changes are assigned to it in ``org_resource``. Re-runnable: inserts skip existing keys and the
backfill only fills NULLs. No person is written (created_by is the seed placeholder).
"""
from lighthouse_poc.access.model import DEFAULT_ORG_ID, DEFAULT_ORG_NAME
from lighthouse_poc.platform.agent_registry import SEED_USER
from lighthouse_poc.platform.dialect import PostgresDialect
from lighthouse_poc.platform.migrations import column_exists, per_dialect, run_sql
from lighthouse_poc.platform.sql import literal

revision = "0010_access_control"
down_revision = "0009_agent_registry"
branch_labels = None
depends_on = None

DELTA = "TBLPROPERTIES ('delta.columnMapping.mode' = 'name')"
ORG = "org_id STRING COMMENT 'organization.org_id (NULL = AgenticPlatform: rows written before AC5)'"

# (schema key, table, column definition): added one by one, each guarded, so a partial run resumes.
NEW_COLUMNS = (
    ("mkt", "use_case", ORG),
    ("mkt", "use_case", "owner_principal_id STRING COMMENT 'principal.principal_id of the owner'"),
    ("mkt", "agent", ORG),
    ("mkt", "agent", "owner_principal_id STRING COMMENT 'principal.principal_id of the owner'"),
    ("mkt", "agent_version", ORG),
    ("mkt", "release_decision", ORG),
    ("mkt", "release_decision", "author_principal_id STRING COMMENT 'principal who created the version (never the reviewer)'"),
    ("mkt", "release_decision", "reviewer_principal_id STRING COMMENT 'principal who decided (signed in)'"),
    ("mkt", "eval_dataset_change", ORG),
    ("obs", "eval_run", ORG),
    ("obs", "eval_run", "started_by STRING COMMENT 'principal.principal_id that started the run'"),
    ("obs", "model_invocation", ORG),
    ("obs", "model_invocation", "principal_id STRING COMMENT 'principal.principal_id of the caller (never an e-mail)'"),
    ("obs", "gateway_usage", ORG),
)
BACKFILL = sorted({(schema, table) for schema, table, column in NEW_COLUMNS if column.startswith("org_id ")})


def _braces(sql: str) -> str:
    return sql.replace("{", "{{").replace("}", "}}")


def _both(build) -> object:
    """One statement for both dialects; ``build(quote, now, text)`` differs in literals, now() and the
    string type (per_dialect variants are not translated)."""
    return per_dialect(databricks=build(literal, "current_timestamp()", "STRING"),
                       postgres=build(PostgresDialect().literal, "now()", "TEXT"))


def _default_org(quote, now: str, text: str) -> str:
    values = ", ".join([quote(DEFAULT_ORG_ID), quote(DEFAULT_ORG_ID), quote(DEFAULT_ORG_NAME),
                        quote("active"), quote(SEED_USER), now])
    return ("INSERT INTO {mkt}.organization (org_id, slug, name, status, created_by, created_at)\n"
            f"SELECT {_braces(values)}\n"
            f"WHERE NOT EXISTS (SELECT 1 FROM {{mkt}}.organization WHERE org_id = {_braces(quote(DEFAULT_ORG_ID))})")


def _resources(resource_type: str, source: str, column: str):
    def build(quote, now: str, text: str) -> str:
        return ("INSERT INTO {mkt}.org_resource (resource_type, resource_name, org_id, owner_principal_id, created_at)\n"
                f"SELECT DISTINCT {_braces(quote(resource_type))}, s.{column}, {_braces(quote(DEFAULT_ORG_ID))}, "
                f"CAST(NULL AS {text}), {now}\n"
                f"FROM {source} s\n"
                f"WHERE s.{column} IS NOT NULL AND NOT EXISTS (SELECT 1 FROM {{mkt}}.org_resource r "
                f"WHERE r.resource_type = {_braces(quote(resource_type))} AND r.resource_name = s.{column})")
    return _both(build)


def _backfill(schema: str, table: str):
    return _both(lambda quote, now, text: f"UPDATE {{{schema}}}.{table} SET org_id = {_braces(quote(DEFAULT_ORG_ID))} "
                                    "WHERE org_id IS NULL")


def upgrade() -> None:
    run_sql(
        """CREATE TABLE IF NOT EXISTS {mkt}.organization (
        org_id STRING NOT NULL COMMENT 'Stable identifier, e.g. agenticplatform',
        slug STRING NOT NULL COMMENT 'URL-safe name, unique',
        name STRING NOT NULL,
        status STRING NOT NULL COMMENT 'active | suspended',
        created_by STRING NOT NULL, created_at TIMESTAMP NOT NULL,
        CONSTRAINT organization_pk PRIMARY KEY (org_id)
    ) COMMENT 'Organizations (business units) of the enterprise (ADR-028)'
    """ + DELTA,
        """CREATE TABLE IF NOT EXISTS {mkt}.principal (
        principal_id STRING NOT NULL,
        kind STRING NOT NULL COMMENT 'user | service',
        email STRING COMMENT 'From the identity provider; an attribute, never the key',
        display_name STRING,
        status STRING NOT NULL COMMENT 'active | disabled',
        home_org_id STRING COMMENT 'Service principals: the org they act for',
        owner_principal_id STRING COMMENT 'Service principals: the person accountable for them',
        created_at TIMESTAMP NOT NULL,
        last_sign_in_at TIMESTAMP,
        CONSTRAINT principal_pk PRIMARY KEY (principal_id)
    ) COMMENT 'People and service identities (ADR-028)'
    """ + DELTA,
        """CREATE TABLE IF NOT EXISTS {mkt}.principal_identity (
        issuer STRING NOT NULL COMMENT 'OIDC issuer (iss)',
        subject STRING NOT NULL COMMENT 'OIDC subject (sub)',
        principal_id STRING NOT NULL,
        provider STRING NOT NULL COMMENT 'dev | databricks_apps | oidc_header | oidc',
        first_seen_at TIMESTAMP NOT NULL,
        last_seen_at TIMESTAMP NOT NULL,
        CONSTRAINT principal_identity_pk PRIMARY KEY (issuer, subject)
    ) COMMENT 'Identity-provider keys of principals (issuer + subject, never e-mail)'
    """ + DELTA,
        """CREATE TABLE IF NOT EXISTS {mkt}.role_binding (
        binding_id STRING NOT NULL,
        principal_id STRING NOT NULL,
        role STRING NOT NULL COMMENT 'Role name in config/access/roles.yaml',
        scope_type STRING NOT NULL COMMENT 'platform | org | resource',
        scope_id STRING COMMENT 'org_id, or <resource_type>:<resource_id>; NULL for platform',
        source STRING NOT NULL COMMENT 'manual | idp_group | bootstrap',
        granted_by STRING NOT NULL,
        granted_at TIMESTAMP NOT NULL,
        expires_at TIMESTAMP,
        revoked_at TIMESTAMP,
        revoked_by STRING,
        CONSTRAINT role_binding_pk PRIMARY KEY (binding_id)
    ) COMMENT 'Who holds which role where; revoked rows are kept (ADR-028)'
    """ + DELTA,
        """CREATE TABLE IF NOT EXISTS {mkt}.idp_group_mapping (
        mapping_id STRING NOT NULL,
        issuer STRING NOT NULL,
        idp_group STRING NOT NULL COMMENT 'Group name or ID in the identity provider',
        org_id STRING COMMENT 'NULL = platform scope',
        role STRING NOT NULL,
        created_by STRING NOT NULL, created_at TIMESTAMP NOT NULL,
        CONSTRAINT idp_group_mapping_pk PRIMARY KEY (mapping_id)
    ) COMMENT 'Identity-provider group -> role in an org, applied at sign-in'
    """ + DELTA,
        """CREATE TABLE IF NOT EXISTS {mkt}.org_resource (
        resource_type STRING NOT NULL COMMENT 'prompt | dataset | scorer',
        resource_name STRING NOT NULL,
        org_id STRING NOT NULL,
        owner_principal_id STRING,
        created_at TIMESTAMP NOT NULL,
        CONSTRAINT org_resource_pk PRIMARY KEY (resource_type, resource_name)
    ) COMMENT 'Org and owner of resources kept outside the platform tables'
    """ + DELTA,
        """CREATE TABLE IF NOT EXISTS {mkt}.auth_session (
        session_hash STRING NOT NULL COMMENT 'SHA-256 of the opaque session ID (the ID itself is never stored)',
        principal_id STRING NOT NULL,
        active_org_id STRING,
        provider STRING NOT NULL,
        issued_at TIMESTAMP NOT NULL,
        last_seen_at TIMESTAMP NOT NULL,
        expires_at TIMESTAMP NOT NULL,
        revoked_at TIMESTAMP,
        CONSTRAINT auth_session_pk PRIMARY KEY (session_hash)
    ) COMMENT 'Server-side sign-in sessions; never seeded'
    """ + DELTA,
        """CREATE TABLE IF NOT EXISTS {mkt}.access_audit (
        event_id STRING NOT NULL,
        occurred_at TIMESTAMP NOT NULL,
        actor_principal_id STRING,
        action STRING NOT NULL COMMENT 'Permission checked, or sign_in, sign_out, grant, revoke, ...',
        org_id STRING,
        target_type STRING,
        target_id STRING,
        outcome STRING NOT NULL COMMENT 'allow | deny | would_deny',
        reason STRING COMMENT 'Rule label, e.g. separation_of_duties',
        request_id STRING,
        CONSTRAINT access_audit_pk PRIMARY KEY (event_id)
    ) COMMENT 'Access audit: ids and rule labels only (no prompt or model output text, tokens or e-mail addresses)'
    """ + DELTA,
    )
    for schema, table, column in NEW_COLUMNS:
        if not column_exists(schema, table, column.split()[0]):
            run_sql(f"ALTER TABLE {{{schema}}}.{table} ADD COLUMNS ({column})")
    run_sql(
        _both(_default_org),
        *(_backfill(schema, table) for schema, table in BACKFILL),
        _resources("prompt", "{mkt}.release_decision", "prompt_name"),
        _resources("prompt", "{obs}.eval_run", "prompt_name"),
        _resources("dataset", "{mkt}.eval_dataset_change", "dataset_name"),
    )


def downgrade() -> None:
    for schema, table, column in reversed(NEW_COLUMNS):
        run_sql(f"ALTER TABLE {{{schema}}}.{table} DROP COLUMNS IF EXISTS ({column.split()[0]})")
    run_sql(*(f"DROP TABLE IF EXISTS {{mkt}}.{t}" for t in (
        "access_audit", "auth_session", "org_resource", "idp_group_mapping", "role_binding",
        "principal_identity", "principal", "organization")))
