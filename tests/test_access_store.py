"""Access-control data model offline (AC2, revision 0010, ADR-028): migration SQL per dialect, named
queries, store mapping and the seed pack rules. The same store runs on real Postgres in
tests/test_postgres_platform.py (local only)."""

import logging
from datetime import datetime, timedelta, timezone

import pytest

from lighthouse_poc.access import DEFAULT_ORG_ID, AccessMode, Decision, Resource, Scope, ScopeType
from lighthouse_poc.access.store import AccessStore, SessionRecord
from lighthouse_poc.platform.access_queries import AccessQueries
from lighthouse_poc.platform.dialect import PostgresDialect
from lighthouse_poc.platform.migrations import SchemaMigrator
from lighthouse_poc.platform.naming import TABLE_SCHEMAS, PlatformNames

LOG = logging.getLogger("test_access_store")
NOW = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)
NAMES = PlatformNames("workspace", "dev_x_")
ACCESS_TABLES = (
    "organization",
    "principal",
    "principal_identity",
    "role_binding",
    "idp_group_mapping",
    "org_resource",
    "auth_session",
    "access_audit",
)
ORG_COLUMN_TABLES = (
    "use_case",
    "agent",
    "agent_version",
    "release_decision",
    "eval_dataset_change",
    "eval_run",
    "model_invocation",
    "gateway_usage",
)


def _revision_sql(dialect=None) -> str:
    kw = {"dialect": dialect} if dialect else {}
    sql = SchemaMigrator(NAMES, LOG, **kw).offline_sql(target="0010_access_control")
    return sql[sql.index("organization (") :]


# ---------------------------------------------------------------- revision
def test_revision_creates_the_tables_and_org_columns_on_databricks():
    sql = _revision_sql()
    for table in ACCESS_TABLES:
        assert f"CREATE TABLE IF NOT EXISTS workspace.dev_x_ai_marketplace.{table} (" in sql or table == "organization"
        assert table in TABLE_SCHEMAS  # platform verify expects them
    for table in ORG_COLUMN_TABLES:
        assert f".{table} ADD COLUMNS (org_id STRING" in sql
        assert f".{table} SET org_id = 'agenticplatform' WHERE org_id IS NULL" in sql
    assert "'agenticplatform', 'agenticplatform', 'Platform Team', 'active', 'lighthouse-seed'" in sql
    assert "WHERE NOT EXISTS" in sql and "CAST(NULL AS STRING)" in sql
    assert "@" not in sql.split("access_audit (")[1].split(";")[0]  # no e-mail in the audit definition


def test_revision_translates_to_postgres():
    sql = _revision_sql(PostgresDialect())
    assert "TBLPROPERTIES" not in sql and " STRING" not in sql.replace("'", "")
    assert "CAST(NULL AS TEXT), now()" in sql
    assert "ADD COLUMN IF NOT EXISTS org_id TEXT" in sql


def test_applied_revisions_stay_pinned():
    """0010 builds on 0009 without editing it."""
    sql_0009 = SchemaMigrator(NAMES, LOG).offline_sql(target="0009_agent_registry")
    assert "organization" not in sql_0009 and "org_id" not in sql_0009


def test_self_approval_revision_renders_for_both_dialects():
    """0011 (AC13, ADR-029) adds organization.self_approval and fills it; 0010 stays as applied."""
    full = SchemaMigrator(NAMES, LOG).offline_sql(target="0011_org_self_approval")
    sql = full[full.index("0011_org_self_approval") :] if "0011_org_self_approval" in full else full
    assert ".organization ADD COLUMNS (self_approval STRING" in sql
    assert "SET self_approval = 'allowed' WHERE self_approval IS NULL" in sql
    pg = SchemaMigrator(NAMES, LOG, dialect=PostgresDialect()).offline_sql(target="0011_org_self_approval")
    assert "ADD COLUMN IF NOT EXISTS self_approval TEXT" in pg
    assert "self_approval" not in SchemaMigrator(NAMES, LOG).offline_sql(target="0010_access_control")


# ----------------------------------------------------------------- queries
Q = AccessQueries(mkt="workspace.dev_x_ai_marketplace")


def test_values_are_quoted_and_lists_are_safe():
    sql = Q.principal_by_identity("https://idp.example/", "x' OR '1'='1")
    assert "subject = 'x\\' OR \\'1\\'=\\'1'" in sql
    assert "idp_group IN" not in Q.mappings_for_groups("iss", []) and "1 = 0" in Q.mappings_for_groups("iss", [])
    assert Q.orgs(10_000, -5).endswith("LIMIT 500")  # page size clamped, offset never negative
    pg = AccessQueries(mkt="lighthouse.dev_x_ai_marketplace", dialect=PostgresDialect())
    assert "'it''s'" in pg.org_by_slug("it's")


def test_bindings_query_skips_revoked_rows_and_scopes_compare_null():
    assert "revoked_at IS NULL" in Q.bindings_for("p1")
    assert "scope_id IS NULL" in Q.bindings_in_scope("platform", None)
    assert "scope_id = 'gb'" in Q.bindings_in_scope("org", "gb")


# ------------------------------------------------------------------- store
class FakeDb:
    def __init__(self, rows=None, fail=False):
        self.rows, self.fail, self.statements = rows or {}, fail, []

    def query(self, sql):
        self.statements.append(sql)
        return next((rows for key, rows in self.rows.items() if key in sql), [])

    def execute(self, sql):
        if self.fail:
            raise RuntimeError("warehouse asleep")
        self.statements.append(sql)


def _store(db):
    ids = iter(f"id{i}" for i in range(100))
    return AccessStore(db.query, db.execute, Q, LOG, clock=lambda: NOW, new_id=lambda: next(ids))


def test_bindings_map_to_value_types():
    db = FakeDb(
        {
            "FROM workspace.dev_x_ai_marketplace.role_binding WHERE principal_id": [
                {
                    "binding_id": "b1",
                    "principal_id": "p1",
                    "role": "reviewer",
                    "scope_type": "org",
                    "scope_id": "gb",
                    "source": "idp_group",
                    "expires_at": "2027-01-01T00:00:00+00:00",
                    "revoked_at": None,
                }
            ]
        }
    )
    [binding] = _store(db).bindings_for("p1")
    assert binding.scope == Scope(ScopeType.ORG, "gb") and binding.source == "idp_group"
    assert binding.effective(NOW) and not binding.effective(datetime(2027, 2, 1, tzinfo=timezone.utc))


def test_unassigned_resources_belong_to_agenticplatform():
    assert _store(FakeDb()).resource_org("prompt", "cat.sch.p") == (DEFAULT_ORG_ID, None)


def test_org_slug_is_validated():
    from lighthouse_poc.access import AccessError

    with pytest.raises(AccessError, match="slug"):
        _store(FakeDb()).create_org("Benefits Team!", "x", "tester")


def test_audit_row_holds_ids_and_rule_only():
    db = FakeDb()
    decision = Decision(False, "prompt.version.approve", "separation_of_duties", "author", "p1", "gb", enforced=False)
    _store(db).record(decision, Resource("prompt_version", "p/2", org_id="gb"), AccessMode.AUDIT)
    [sql] = db.statements
    assert "'would_deny'" in sql and "'separation_of_duties'" in sql and "'prompt_version'" in sql


def test_audit_write_failure_is_logged_not_raised(caplog):
    with caplog.at_level(logging.ERROR, logger=LOG.name):
        _store(FakeDb(fail=True)).record_event("grant", "p1", "gb", "role_binding", "b1", "allow")
    assert any(r.getMessage() == "access_audit_write_failed" for r in caplog.records)


def test_session_validity_covers_revocation_expiry_and_idle():
    s = SessionRecord("h", "p1", "gb", "oidc", NOW, NOW, NOW + timedelta(hours=8))
    assert s.valid(NOW + timedelta(minutes=30), idle_limit=timedelta(hours=1))
    assert not s.valid(NOW + timedelta(hours=2), idle_limit=timedelta(hours=1))
    assert not s.valid(NOW + timedelta(hours=9))
    assert not SessionRecord("h", "p1", None, "oidc", NOW, NOW, NOW + timedelta(hours=8), revoked_at=NOW).valid(NOW)


# --------------------------------------------------------------- seed pack
def test_seed_pack_seeds_orgs_but_never_people_sessions_or_audit():
    from lighthouse_poc.platform.seed_pack import CORE_TABLES, PERSON_FIELDS, USAGE_TABLES

    seeded = {t.name for t in CORE_TABLES + USAGE_TABLES}
    assert {"organization", "idp_group_mapping", "org_resource"} <= seeded
    assert not {"principal", "principal_identity", "role_binding", "auth_session", "access_audit"} & seeded
    assert {"issuer", "owner_principal_id", "reviewer_principal_id"} <= PERSON_FIELDS


class _Result:
    def __init__(self, rows=None, rowcount=-1):
        self._rows, self.rowcount, self.returns_rows = rows, rowcount, rows is not None

    def mappings(self):
        return self

    def first(self):
        return self._rows[0] if self._rows else None


@pytest.mark.parametrize(
    ("result", "expected"),
    [
        (_Result(rowcount=1), 1),  # Postgres
        (_Result(rowcount=0), 0),
        (_Result(rows=[{"num_affected_rows": 0}]), 0),  # a Databricks SQL warehouse answers a write with its counts
        (_Result(rows=[{"num_affected_rows": 2}]), 2),
        (_Result(rowcount=-1), None),  # the database does not say
        (_Result(rows=[{}]), None),
    ],
)
def test_the_number_of_rows_a_write_changed(result, expected):
    from lighthouse_poc.platform.dialect import changed_rows

    assert changed_rows(result) == expected
