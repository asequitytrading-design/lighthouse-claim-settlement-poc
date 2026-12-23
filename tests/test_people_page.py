"""PF5 without a database: the in-memory store answers the active-admin check and the People page as the SQL store does
(`tests/test_postgres_people_page.py` checks the SQL store against Postgres), and the new query renders in every dialect."""

from datetime import datetime, timedelta, timezone

from lighthouse_poc.access.catalog import ORG_ADMIN_ROLE
from lighthouse_poc.access.memory_store import MemoryAccessStore
from lighthouse_poc.access.model import Scope
from lighthouse_poc.platform.access_queries import AccessQueries
from lighthouse_poc.platform.dialect import DatabricksDialect, PostgresDialect

NOW = datetime(2026, 12, 22, tzinfo=timezone.utc)


def _store() -> MemoryAccessStore:
    store = MemoryAccessStore(clock=lambda: NOW)
    for org in ("o1", "o2"):
        store.create_org(org, f"Org {org}", "test")
    return store


def _person(store, org="o1", role=ORG_ADMIN_ROLE, status="active", expires_at=None):
    person = store.create_principal(
        email=f"{store.new_id()[:8]}@example.com", display_name="P", home_org_id=org, status=status
    )
    binding = (
        store.add_binding(person.principal_id, role, Scope.org(org), "test", expires_at=expires_at) if role else None
    )
    return person, binding


def test_the_memory_store_counts_only_an_active_person_with_an_effective_admin_binding():
    store = _store()
    assert store.has_active_org_admin("o1", ORG_ADMIN_ROLE) is False
    _person(store, role="developer")
    _person(store, status="suspended")
    _person(store, status="invited")
    _person(store, expires_at=NOW - timedelta(minutes=1))
    _, revoked = _person(store)
    store.revoke_binding(revoked.binding_id, "test")
    _person(store, org="o2")  # another organization's admin
    assert store.has_active_org_admin("o1", ORG_ADMIN_ROLE) is False
    _person(store, expires_at=NOW + timedelta(days=1))
    assert store.has_active_org_admin("o1", ORG_ADMIN_ROLE) is True


def test_the_memory_people_page_equals_people_and_counts():
    store = _store()
    for status in ("active", "active", "invited", "suspended"):
        _person(store, role="developer", status=status)
    for q in (None, "example", "nobody"):
        for status in (None, "active", "invited", "suspended"):
            rows, total, counts = store.people_page("o1", 2, 0, q, status)
            assert (rows, total) == store.people("o1", 2, 0, q, status)
            assert counts == store.people_by_status("o1")


def test_the_active_admin_query_renders_in_every_dialect_as_one_existence_read():
    for dialect in (DatabricksDialect(), PostgresDialect()):
        sql = AccessQueries(mkt="c.p_ai_marketplace", dialect=dialect).active_org_admin("o1", ORG_ADMIN_ROLE, NOW)
        assert "JOIN c.p_ai_marketplace.principal p ON p.principal_id = b.principal_id" in sql
        assert "b.revoked_at IS NULL" in sql and "b.expires_at IS NULL OR b.expires_at >" in sql
        assert "COALESCE(p.status, '') IN ('', 'active')" in sql and sql.endswith("LIMIT 1")
