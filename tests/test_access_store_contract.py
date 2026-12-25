"""X-97: the access store's ports, and one contract both stores keep: SQL (on Postgres) and in-memory (dev sign-in and
offline tests). What one accepts, returns or refuses, the other does too."""

from __future__ import annotations

import inspect
import logging
import os
import uuid
from datetime import timedelta

import pytest

from lighthouse_poc.access import ports
from lighthouse_poc.access.errors import AccessError
from lighthouse_poc.access.memory_store import MemoryAccessStore
from lighthouse_poc.access.model import DEFAULT_ORG_ID, AccessMode, Decision, Resource, Scope
from lighthouse_poc.access.names import OrgNameTaken
from lighthouse_poc.access.people import EmailTaken
from lighthouse_poc.access.store import AccessStore, DuplicateOrg, OrgNotFound, ResourceTarget

URL = os.environ.get("LIGHTHOUSE_TEST_PG_URL")
LOG = logging.getLogger("test_access_store_contract")
PORTS = (
    ports.OrgStore,
    ports.PeopleStore,
    ports.BindingStore,
    ports.SessionStore,
    ports.ResourceStore,
    ports.AuditStore,
)


def _methods(cls) -> dict:
    return {n: f for n, f in vars(cls).items() if inspect.isfunction(f) and not n.startswith("_")}


@pytest.mark.parametrize("store_class", [AccessStore, MemoryAccessStore])
def test_each_store_has_every_port_method_with_the_same_parameters(store_class):
    for port in PORTS:
        for name, declared in _methods(port).items():
            implemented = _methods(store_class).get(name)
            assert implemented, f"{store_class.__name__} lacks {port.__name__}.{name}"
            want, got = inspect.signature(declared).parameters, inspect.signature(implemented).parameters
            assert [(p.name, p.default) for p in want.values()] == [(p.name, p.default) for p in got.values()], name


def test_the_ports_together_are_what_the_sql_store_offers():
    declared = [name for port in PORTS for name in _methods(port)]
    assert len(declared) == len(set(declared)), "a method belongs to one port"
    assert set(declared) == set(_methods(AccessStore))


@pytest.fixture(scope="module")
def pg():
    from sqlalchemy import create_engine, make_url, text

    from lighthouse_poc.platform.dialect import PostgresDialect
    from lighthouse_poc.platform.migrations import SchemaMigrator
    from lighthouse_poc.platform.naming import PlatformNames

    engine = create_engine(URL, isolation_level="AUTOCOMMIT")
    names = PlatformNames(make_url(URL).database, f"pgs{uuid.uuid4().hex[:6]}_")
    assert SchemaMigrator(names, LOG, engine=engine, dialect=PostgresDialect()).upgrade("head")
    yield engine, names
    with engine.connect() as c:
        for schema in names.schemas:
            c.execute(text(f"DROP SCHEMA IF EXISTS {schema} CASCADE"))
    engine.dispose()


@pytest.fixture(scope="module")
def ops_schema():
    """The access tables on the operational store (PF8, ops_0004), in a schema of their own."""
    from sqlalchemy import create_engine, text

    from lighthouse_poc.config import OpsStoreConfig
    from lighthouse_poc.platform.ops_store import OpsMigrator, OpsStore

    schema = f"t_acc_{uuid.uuid4().hex[:8]}"
    ops = OpsStore(OpsStoreConfig(kind="postgres", url=URL, schema=schema))
    OpsMigrator(ops, LOG).upgrade(queue=False)
    yield schema
    engine = create_engine(URL)
    with engine.begin() as c:
        c.execute(text(f"DROP SCHEMA IF EXISTS {schema} CASCADE"))
    engine.dispose()


@pytest.fixture(params=["memory", "sql", "ops"])
def store(request):
    if request.param == "memory":
        return MemoryAccessStore(LOG)
    if not URL:
        pytest.skip("LIGHTHOUSE_TEST_PG_URL not set (local Postgres only)")
    from sqlalchemy import text

    from lighthouse_poc.platform.access_queries import AccessQueries
    from lighthouse_poc.platform.dialect import PostgresDialect, changed_rows

    engine, names = request.getfixturevalue("pg")

    def query(sql):
        with engine.connect() as c:
            return [dict(r._mapping) for r in c.execute(text(sql.replace(":", "\\:")))]

    def execute(sql):
        with engine.begin() as c:
            return changed_rows(c.execute(text(sql.replace(":", "\\:"))))

    mkt = f"{names.catalog}.{names.marketplace}"
    platform = AccessQueries(mkt=mkt, dialect=PostgresDialect())
    if request.param == "sql":
        return AccessStore(query, execute, platform, LOG)
    # ops: people, bindings, sessions and audit in the operational schema; resources and shares stay in the platform
    schema = request.getfixturevalue("ops_schema")
    ops_query, ops_execute = _sql_on(URL, text, changed_rows)
    return AccessStore(
        ops_query,
        ops_execute,
        AccessQueries(mkt=schema, dialect=PostgresDialect()),
        LOG,
        resources=ResourceTarget(query, execute, platform),
    )


def _sql_on(url, text, changed_rows):
    from sqlalchemy import create_engine

    engine = create_engine(url, isolation_level="AUTOCOMMIT")

    def query(sql):
        with engine.connect() as c:
            return [dict(r._mapping) for r in c.execute(text(sql.replace(":", "\\:")))]

    def execute(sql):
        with engine.begin() as c:
            return changed_rows(c.execute(text(sql.replace(":", "\\:"))))

    return query, execute


def _tag() -> str:
    """The SQL store keeps what earlier cases wrote: every case names its own things."""
    return uuid.uuid4().hex[:10]


def _org(store):
    tag = _tag()
    return store.create_org(f"team-{tag}", f"Team {tag}", "test")


def _person(store, org_id, **given):
    tag = _tag()
    values = {"email": f"{tag}@example.com", "display_name": f"Person {tag}", "email_key": f"{tag}@example.com"}
    return store.create_principal(home_org_id=org_id, **{**values, **given})


def test_organizations(store):
    org = _org(store)
    assert store.require_org(org.org_id).name == org.name and store.get_org("nothing-here") is None
    with pytest.raises(OrgNotFound):
        store.require_org("nothing-here")
    with pytest.raises(DuplicateOrg):
        store.create_org(org.slug, f"Other {_tag()}", "test")
    with pytest.raises(OrgNameTaken):
        store.create_org(f"team-{_tag()}", org.name.upper(), "test")
    renamed = f"Renamed {_tag()}"
    store.rename_org(org.org_id, renamed)
    store.set_org_status(org.org_id, "suspended")
    store.set_org_self_approval(org.org_id, "blocked")
    after = store.require_org(org.org_id)
    assert (after.name, after.active, after.allows_self_approval) == (renamed, False, False)
    listed, total = store.list_orgs(limit=10, org_ids=[org.org_id])
    assert [o.org_id for o in listed] == [org.org_id] and total == 1


def test_people(store):
    org, other = _org(store), _org(store)
    person = _person(store, org.org_id)
    assert store.get_principal(person.principal_id).email == person.email and store.get_principal(_tag()) is None
    assert [p.principal_id for p in store.find_by_email(person.email.upper())] == [person.principal_id]
    assert [p.principal_id for p in store.find_by_email_key(person.email)] == [person.principal_id]
    assert store.find_by_email_key(None) == [] and not store.email_key_free(person.email)
    assert store.email_key_free(person.email, except_principal=person.principal_id)
    with pytest.raises(EmailTaken):
        _person(store, org.org_id, email=person.email, email_key=person.email)

    store.link_identity("https://issuer", person.principal_id, person.principal_id, "oidc")
    assert store.find_by_identity("https://issuer", person.principal_id).principal_id == person.principal_id
    store.record_sign_in(person, "https://issuer", person.principal_id)

    invited = _person(store, org.org_id, status="invited")
    store.activate_invited(invited.principal_id)
    assert store.get_principal(invited.principal_id).status == "active"
    store.set_principal_active(person.principal_id, False)
    assert store.get_principal(person.principal_id).active is False
    store.set_principal_status(person.principal_id, "active")
    store.update_person(person.principal_id, "New Name")
    assert store.get_principal(person.principal_id).display_name == "New Name"

    store.add_binding(person.principal_id, "developer", Scope.org(org.org_id), "test")
    found, total = store.people(org.org_id, q="new name")
    assert total == 1 and [b.role for b in found[0][1]] == ["developer"]
    page, total, by_status = store.people_page(org.org_id)
    assert (total, by_status) == (2, {"active": 2}) and len(page) == 2
    assert store.people_by_status(org.org_id) == {"active": 2}

    assert store.move_home_org(person.principal_id, org.org_id, other.org_id) is True
    assert store.move_home_org(person.principal_id, org.org_id, org.org_id) is False  # it moved on
    store.set_home_org(person.principal_id, org.org_id)
    assert store.get_principal(person.principal_id).home_org_id == org.org_id

    store.delete_principal(invited.principal_id)
    assert store.get_principal(invited.principal_id) is None and store.people(org.org_id)[1] == 1
    operator = _person(store, None)
    store.add_binding(operator.principal_id, "auditor", Scope.platform(), "test")
    assert [p.principal_id for p, _ in store.platform_people(q=operator.email)[0]] == [operator.principal_id]


def test_a_move_someone_else_already_made_is_not_reported_as_this_ones(store):
    """UM4: a second move planned on the old organization changes nothing and is told so."""
    org, other = _org(store), _org(store)
    person = _person(store, org.org_id)
    assert store.move_home_org(person.principal_id, org.org_id, other.org_id) is True
    assert store.move_home_org(person.principal_id, org.org_id, other.org_id) is False


def test_bindings_and_group_mappings(store):
    org = _org(store)
    person = _person(store, org.org_id)
    assert not store.has_active_org_admin(org.org_id, "org_admin")
    binding = store.add_binding(person.principal_id, "org_admin", Scope.org(org.org_id), "test")
    assert store.has_active_org_admin(org.org_id, "org_admin")
    assert store.get_binding(binding.binding_id).role == "org_admin"
    assert [b.binding_id for b in store.bindings_for(person.principal_id)] == [binding.binding_id]
    assert [b.binding_id for b in store.bindings_in_scope(Scope.org(org.org_id))] == [binding.binding_id]
    assert store.org_ids_of(person.principal_id) == [org.org_id]
    members, total = store.members(org.org_id)
    assert total == 1 and members[0]["principal_id"] == person.principal_id
    store.revoke_binding(binding.binding_id, "test")
    assert list(store.bindings_for(person.principal_id)) == [] and store.org_ids_of(person.principal_id) == []

    group = f"group-{_tag()}"
    mapping = store.add_mapping("https://issuer", group, org.org_id, "developer", "test")
    assert [m.mapping_id for m in store.mappings_for_groups("https://issuer", [group])] == [mapping.mapping_id]
    assert store.mappings_for_groups("https://issuer", []) == []
    assert [m.mapping_id for m in store.mappings_for_org(org.org_id)] == [mapping.mapping_id]
    store.remove_mapping(mapping.mapping_id)
    assert store.mappings_for_org(org.org_id) == []


def test_resources_and_shares(store):
    org, other = _org(store), _org(store)
    name = f"prompt-{_tag()}"
    assert (
        store.resource_org("prompt", name) == (DEFAULT_ORG_ID, None) and store.resource_status("prompt", name) is None
    )
    store.assign_resource("prompt", name, org.org_id, "owner-1")
    assert store.resource_org("prompt", name) == (org.org_id, "owner-1")
    with pytest.raises(AccessError):
        store.assign_resource("prompt", name, other.org_id)
    assert store.resource_map("prompt")[name] == (org.org_id, "owner-1")
    assert store.resources_of("prompt", [org.org_id]) == [name]
    store.reown_resource("prompt", name, org.org_id, "owner-2")
    assert store.resource_org("prompt", name) == (org.org_id, "owner-2")
    store.move_resource("prompt", name, other.org_id)
    assert store.resource_org("prompt", name)[0] == other.org_id
    store.retire_resource("prompt", name, "owner-2")
    status = store.resource_status("prompt", name)
    assert status["status"] == "retired" and status["retired_by"] == "owner-2" and status["retired_at"]

    reader = _tag()
    share = store.add_share("prompt", name, other.org_id, "person", reader, "view", False, "owner-2")
    assert [s.share_id for s in store.shares_for("prompt", reader, [])] == [share.share_id]
    assert [s.share_id for s in store.shares_of("prompt", name)] == [share.share_id]
    store.revoke_share(share.share_id, "owner-2")
    assert store.shares_for("prompt", reader, []) == [] and store.shares_of("prompt", name) == []


def test_sessions(store):
    org = _org(store)
    person = _person(store, org.org_id)
    store.add_binding(person.principal_id, "developer", Scope.org(org.org_id), "test")
    digest, expires = _tag(), store.clock() + timedelta(hours=1)
    store.create_session(digest, person.principal_id, org.org_id, "dev", expires)
    assert store.open_sessions(person.principal_id) == 1
    found = store.resolve_session(digest)
    assert found.principal.principal_id == person.principal_id and [b.role for b in found.bindings] == ["developer"]
    assert list(found.orgs) == [org.org_id] and store.resolve_session(_tag()) is None

    seen = store.get_session(digest).last_seen_at
    store.touch_session(digest, only_if_older_than=seen - timedelta(minutes=1))
    assert store.get_session(digest).last_seen_at == seen
    store.touch_session(digest, active_org_id=DEFAULT_ORG_ID)
    assert store.get_session(digest).active_org_id == DEFAULT_ORG_ID

    store.revoke_session(digest)
    assert store.get_session(digest).revoked_at and store.open_sessions(person.principal_id) == 0
    second = _tag()
    store.create_session(second, person.principal_id, org.org_id, "dev", expires)
    store.end_sessions(person.principal_id)
    assert store.get_session(second).revoked_at
    third = _tag()
    store.create_session(third, person.principal_id, org.org_id, "dev", expires)
    store.set_principal_status(person.principal_id, "suspended")
    assert store.get_session(third).revoked_at  # suspending ends the sessions at once


def test_audit(store):
    org = _org(store)
    request = _tag()
    store.record_event("prompt.view", "p1", org.org_id, "prompt", "x" * 300, "allow", "role", request_id=request)
    decision = Decision(False, "prompt.approve", "no_permission", "not held", "p1", org.org_id, False)
    store.record(decision, Resource.org(org.org_id), AccessMode.AUDIT)
    events, total = store.audit(limit=10, org_ids=[org.org_id])
    assert total == 2 and {e["outcome"] for e in events} == {"allow", "would_deny"}
    assert max(len(str(e["target_id"])) for e in events) == 200
    assert [e["action"] for e in store.audit_of_request(request, "prompt.view")] == ["prompt.view"]
