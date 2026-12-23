"""PF1 against Postgres: the access context of a request is read at once, and every access rule still holds on the very
next request (ADR-046, PD-2). The store, the sign-in and the app are the real ones; the numbers are the statements the
store was asked for."""

import logging
import os
import uuid
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from lighthouse_poc.access import RoleCatalog
from lighthouse_poc.access.admin import AccessAdmin
from lighthouse_poc.access.authorizer import Authorizer
from lighthouse_poc.access.model import AccessMode, Scope
from lighthouse_poc.access.providers import DevDirectory, DevPersonaProvider
from lighthouse_poc.access.request_scope import request_scope
from lighthouse_poc.access.runtime import AccessRuntime
from lighthouse_poc.access.signin import SignInService
from lighthouse_poc.access.store import AccessStore
from lighthouse_poc.api.app import create_app
from lighthouse_poc.api.services import AppServices
from lighthouse_poc.api.settings import AppSettings
from lighthouse_poc.config import load_profile
from lighthouse_poc.platform.access_queries import AccessQueries
from lighthouse_poc.platform.dialect import PostgresDialect
from lighthouse_poc.sessions.store import SqliteSessionStore
from tests.test_access_enforcement import Registry

URL = os.environ.get("LIGHTHOUSE_TEST_PG_URL")
pytestmark = pytest.mark.skipif(not URL, reason="LIGHTHOUSE_TEST_PG_URL not set (local Postgres only)")
LOG = logging.getLogger("test_postgres_access_context")
DIRECTORY = DevDirectory.load()
ORG = "agenticplatform"


@pytest.fixture(scope="module")
def pg():
    from sqlalchemy import create_engine, make_url, text

    from lighthouse_poc.platform.migrations import SchemaMigrator
    from lighthouse_poc.platform.naming import PlatformNames

    engine = create_engine(URL, isolation_level="AUTOCOMMIT")
    names = PlatformNames(make_url(URL).database, f"pgc{uuid.uuid4().hex[:6]}_")
    assert SchemaMigrator(names, LOG, engine=engine, dialect=PostgresDialect()).upgrade("head")
    yield engine, names
    with engine.connect() as c:
        for schema in names.schemas:
            c.execute(text(f"DROP SCHEMA IF EXISTS {schema} CASCADE"))
    engine.dispose()


class Setup:
    """A store on the test schema that counts the statements asked of it while ``counting`` is set."""

    def __init__(self, pg):
        from sqlalchemy import text

        engine, names = pg
        self.statements: list[str] = []
        self.counting = False

        def query(sql):
            if self.counting:
                self.statements.append(sql)
            with engine.connect() as c:
                return [dict(r._mapping) for r in c.execute(text(sql))]

        def execute(sql):
            with engine.begin() as c:
                c.execute(text(sql))

        self.store = AccessStore(
            query, execute, AccessQueries(mkt=f"{names.catalog}.{names.marketplace}", dialect=PostgresDialect()), LOG
        )
        self.catalog = RoleCatalog.load()
        self.authorizer = Authorizer(self.catalog, self.store, mode="enforce", audit=self.store, logger=LOG)
        self.admin = AccessAdmin(self.store, self.authorizer)
        self.signin = SignInService(self.store, self.authorizer)
        for group, org, role in (
            ("lh-ap-admins", ORG, "org_admin"),
            ("lh-ap-developers", ORG, "developer"),
            ("lh-platform-admins", None, "superadmin"),
        ):
            self.store.add_mapping(DIRECTORY.issuer, group, org, role, "test")

    def person(self, role="developer", org=ORG, status="active"):
        who = uuid.uuid4().hex[:8]
        person = self.store.create_principal(
            email=f"{who}@example.com",
            display_name=f"Person {who}",
            home_org_id=org,
            status=status,
            email_key=f"{who}@example.com",
        )
        binding = self.store.add_binding(person.principal_id, role, Scope.org(org), "manual") if role else None
        return person, binding

    def session(self, person, org=ORG):
        import hashlib

        token = uuid.uuid4().hex
        digest = hashlib.sha256(token.encode()).hexdigest()
        self.store.create_session(
            digest, person.principal_id, org, "dev", self.store.clock() + __import__("datetime").timedelta(hours=1)
        )
        return token, digest

    def app(self):
        runtime = AccessRuntime(
            AccessMode.ENFORCE,
            self.catalog,
            self.authorizer,
            DevPersonaProvider(DIRECTORY),
            self.store,
            self.signin,
            self.admin,
            DIRECTORY,
            DIRECTORY.issuer,
        )
        services = AppServices(
            load_profile("local", env={}),
            AppSettings(session_store="sqlite", sqlite_path=":memory:"),
            SqliteSessionStore(":memory:"),
            LOG,
            query=lambda sql: [],
            registry_service=Registry(),
        )
        services.access_runtime = runtime
        return create_app(services)

    def login(self, app, persona):
        client = TestClient(app)
        assert client.post("/auth/dev/login", json={"persona": persona}).status_code == 200
        return client

    def reads(self, call):
        """The statements the store was asked for while ``call`` ran."""
        self.statements.clear()
        self.counting = True
        try:
            call()
        finally:
            self.counting = False
        return list(self.statements)


@pytest.fixture()
def env(pg):
    return Setup(pg)


def _headers(client):
    return {"x-lighthouse-csrf": client.cookies.get("lh_csrf")}


# ----------------------------------------------------------------- the one statement
def test_one_statement_reads_the_session_the_person_the_bindings_and_their_organizations(env):
    person, binding = env.person("org_admin")
    _, digest = env.session(person)
    found = []
    statements = env.reads(lambda: found.append(env.store.resolve_session(digest)))
    assert len(statements) == 1
    (resolved,) = found
    assert resolved.session.session_hash == digest and resolved.principal.principal_id == person.principal_id
    assert [b.binding_id for b in resolved.bindings] == [binding.binding_id] and list(resolved.orgs) == [ORG]
    assert env.store.resolve_session("no-such-session") is None


def test_it_gives_what_the_separate_reads_gave(env):
    admin, _ = env.person("org_admin")
    nobody, _ = env.person(None)
    mixed, revoked = env.person("developer")
    env.store.add_binding(mixed.principal_id, "reviewer", Scope.org(ORG), "manual")
    env.store.revoke_binding(revoked.binding_id, "test")
    for person in (admin, nobody, mixed):
        _, digest = env.session(person)
        one = env.store.resolve_session(digest)
        assert one.session == env.store.get_session(digest) and one.principal == env.store.get_principal(
            person.principal_id
        )
        assert sorted(b.binding_id for b in one.bindings) == sorted(
            b.binding_id for b in env.store.bindings_for(person.principal_id)
        )
        assert {o.org_id for o in one.orgs.values()} == {b.scope.id for b in one.bindings if b.scope.id}
    assert [b.role for b in env.store.resolve_session(env.session(mixed)[1]).bindings] == [
        "reviewer"
    ]  # the revoked one is gone
    assert env.store.resolve_session(env.session(nobody)[1]).bindings == ()  # a person with none


def test_a_person_with_a_platform_role_needs_one_more_read_the_list_of_organizations_without_a_count(env):
    org_person, _ = env.person("org_admin")
    root = env.store.create_principal(
        email="root@example.com", display_name="Root", home_org_id=ORG, status="active", email_key="root@example.com"
    )
    env.store.add_binding(root.principal_id, "superadmin", Scope.platform(), "manual")
    one = env.reads(lambda: env.signin.resolve(env.session(org_person)[0]))
    two = env.reads(lambda: env.signin.resolve(env.session(root)[0]))
    assert len(one) == 1 and len(two) == 2 and not any("count(*)" in s for s in two)


# ----------------------------------------------------------- statements per request
def test_an_idle_poll_me_and_the_prompt_list_ask_the_store_for_very_little(env):
    app = env.app()
    admin = env.login(app, "ap-admin")
    developer = env.login(app, "ap-developer")
    root = env.login(app, "platform-admin")
    assert (
        len(env.reads(lambda: admin.get("/api/jobs"))) == 1
    )  # from 5, and 7 on the client's workspace (Q6: Activity's list)
    assert len(env.reads(lambda: developer.get("/api/jobs"))) == 1
    assert len(env.reads(lambda: admin.get("/api/me"))) == 1
    assert len(env.reads(lambda: root.get("/api/me"))) == 2  # a platform role also lists every organization
    # PF4: the shell's one start call costs what /api/me costs; liveness adds nothing of its own (with a cookie the
    # session is resolved as on every request, PD-2 lets only static files skip that; a probe without one costs 0)
    assert len(env.reads(lambda: admin.get("/api/bootstrap"))) == 1
    assert len(env.reads(lambda: root.get("/api/bootstrap"))) == 2
    assert len(env.reads(lambda: admin.get("/api/health"))) == 1
    assert env.reads(lambda: TestClient(app).get("/api/health")) == []
    prompts = env.reads(lambda: developer.get("/api/prompts"))
    assert len(prompts) <= 3  # the access context, the prompts' organizations and shares (from 17)


def test_the_built_ui_files_cost_no_statement_and_a_data_route_is_never_skipped(env, tmp_path):
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "app.js").write_text("console.log(1)")
    (tmp_path / "index.html").write_text("<html></html>")
    app = env.app()
    # the app of the fixture serves no UI: ask the real prefix rule instead
    from lighthouse_poc.api.auth import STATIC_PREFIXES

    assert STATIC_PREFIXES == ("/assets/",)
    client = env.login(app, "ap-developer")
    assert len(env.reads(lambda: client.get("/assets/app.js"))) == 0
    assert len(env.reads(lambda: client.get("/api/assets/app.js"))) >= 1  # the prefix is anchored: not a data route
    assert len(env.reads(lambda: client.get("/api/me"))) == 1


# ------------------------------------------------- every access rule on the very next request
def test_a_revoked_session_is_refused_on_the_next_request(env):
    app = env.app()
    client = env.login(app, "ap-developer")
    assert client.get("/api/me").json()["signed_in"] is True
    env.store.revoke_session(_hash(client))
    assert client.get("/api/me").json()["signed_in"] is False
    assert client.get("/api/prompts").status_code in (401, 403)


def test_a_suspended_person_is_refused_on_the_next_request(env):
    app = env.app()
    client = env.login(app, "ap-developer")
    me = client.get("/api/me").json()["principal"]["principal_id"]
    assert client.get("/api/prompts").status_code == 200
    env.store.set_principal_status(me, "suspended")
    assert client.get("/api/me").json()["signed_in"] is False
    assert client.get("/api/prompts").status_code in (401, 403)
    env.store.set_principal_status(me, "active")
    assert client.get("/api/me").json()["signed_in"] is False  # a suspension ended its sessions: they do not come back
    assert env.login(app, "ap-developer").get("/api/me").json()["signed_in"] is True  # a new sign-in works at once


def test_a_role_granted_shows_on_the_next_request_and_one_revoked_goes_at_once(env):
    app = env.app()
    client = env.login(app, "ap-developer")
    me = client.get("/api/me").json()
    pid = me["principal"]["principal_id"]
    assert "reviewer@org" not in me["roles"] and "developer@org" in me["roles"]
    granted = env.store.add_binding(pid, "reviewer", Scope.org(ORG), "manual")
    assert "reviewer@org" in client.get("/api/me").json()["roles"]
    env.store.revoke_binding(granted.binding_id, "test")
    assert "reviewer@org" not in client.get("/api/me").json()["roles"]
    developer = next(b for b in env.store.bindings_for(pid) if b.role == "developer")
    env.store.revoke_binding(developer.binding_id, "test")
    assert "developer@org" not in client.get("/api/me").json().get("roles", [])


def test_a_suspended_organization_stops_its_people_on_the_next_request(env):
    app = env.app()
    org = env.store.create_org(f"pfx-{uuid.uuid4().hex[:6]}", "Temporary", "test")
    person, _ = env.person("developer", org=org.org_id)
    token, _ = env.session(person, org.org_id)
    client = TestClient(app)
    client.cookies.set("lh_session", token)
    before = client.get("/api/me").json()
    assert before["signed_in"] is True and before["active_org"]["org_id"] == org.org_id and before["roles"]
    env.store.set_org_status(org.org_id, "suspended")
    after = client.get("/api/me").json()
    assert not after.get("active_org") and not after.get("roles")  # no organization, no role: nothing to act in
    env.store.set_org_status(org.org_id, "active")
    assert client.get("/api/me").json()["active_org"]["org_id"] == org.org_id  # and back on the next request


def test_switching_organization_shows_on_the_next_request_and_a_foreign_one_is_refused(env):
    app = env.app()
    other = env.store.create_org(f"pfx-{uuid.uuid4().hex[:6]}", "Another", "test")
    root = env.login(app, "platform-admin")
    assert root.post("/api/me/org", json={"org_id": other.org_id}, headers=_headers(root)).status_code == 200
    assert root.get("/api/me").json()["active_org"]["org_id"] == other.org_id
    developer = env.login(app, "ap-developer")
    refused = developer.post("/api/me/org", json={"org_id": other.org_id}, headers=_headers(developer))
    assert refused.status_code >= 400 and developer.get("/api/me").json()["active_org"]["org_id"] == ORG


def test_the_conditional_session_write_changes_the_row_once_on_postgres(env):
    """PF3: of several writers of the same session at the same moment (other processes), one changes the row."""
    from datetime import timedelta

    person, _ = env.person("developer")
    _, digest = env.session(person)
    first_seen = env.store.get_session(digest).last_seen_at
    later = first_seen + timedelta(minutes=5)
    cutoff = later - timedelta(seconds=60)
    env.store.clock = lambda: later
    env.store.touch_session(digest, only_if_older_than=cutoff)  # due: the row was last seen long before
    assert env.store.get_session(digest).last_seen_at == later
    env.store.clock = lambda: later + timedelta(seconds=5)
    env.store.touch_session(digest, only_if_older_than=cutoff)  # a second writer, same cutoff: no change
    assert env.store.get_session(digest).last_seen_at == later
    env.store.touch_session(digest)  # an unconditional one (organization switch) still writes
    assert env.store.get_session(digest).last_seen_at == later + timedelta(seconds=5)
    env.store.revoke_session(digest)
    env.store.clock = lambda: later + timedelta(minutes=9)
    env.store.touch_session(digest)  # a revoked session is never touched
    assert env.store.get_session(digest).last_seen_at == later + timedelta(seconds=5)


def test_requests_of_a_session_whose_time_is_stale_write_it_once_over_http(env):
    app = env.app()
    client = env.login(app, "ap-developer")
    digest = _hash(client)
    stale = env.store.clock() - timedelta(minutes=10)
    # (the store has no setter for the last-seen time: write it the way a touch does)
    env.store._execute_raw(env.store.q.touch_session(digest, stale))
    assert env.store.get_session(digest).last_seen_at == stale
    statements = env.reads(lambda: [client.get("/api/me") for _ in range(5)])
    assert sum(1 for x in statements if "FROM" in x) == 5  # five requests, one read each
    assert env.store.get_session(digest).last_seen_at > stale  # and the time was brought up to date


# ------------------------------------------------------------------- inside one request
def test_a_write_in_the_middle_of_a_request_is_seen_by_the_rest_of_it(env):
    person, binding = env.person("developer")
    with request_scope():
        assert [b.role for b in env.store.bindings_for(person.principal_id)] == ["developer"]
        env.store.revoke_binding(binding.binding_id, "test")
        assert env.store.bindings_for(person.principal_id) == []
        env.store.add_binding(person.principal_id, "viewer", Scope.org(ORG), "manual")
        assert [b.role for b in env.store.bindings_for(person.principal_id)] == ["viewer"]


def test_nothing_is_kept_between_two_requests(env):
    person, binding = env.person("developer")
    with request_scope():
        assert len(env.store.bindings_for(person.principal_id)) == 1
    env.store.revoke_binding(binding.binding_id, "test")
    with request_scope():
        assert env.store.bindings_for(person.principal_id) == []


def _hash(client):
    import hashlib

    return hashlib.sha256(client.cookies.get("lh_session").encode()).hexdigest()
