"""PF5 against Postgres: the People page needs a fixed, small number of statements whatever the number of admins, and
the active-admin check, the totals and the counts by status say exactly what the separate reads said before.

The store, the sign-in and the app are the real ones (PF1's harness in ``test_postgres_access_context``); the numbers are
the statements the store was asked for."""

import uuid
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from lighthouse_poc.access.catalog import ORG_ADMIN_ROLE
from lighthouse_poc.access.model import Scope
from tests.test_postgres_access_context import URL, Setup, pg  # noqa: F401  (pg: the module's schema)

pytestmark = pytest.mark.skipif(not URL, reason="LIGHTHOUSE_TEST_PG_URL not set (local Postgres only)")
PAGE = "/api/access/orgs/{org}/people?limit=10&offset=0"


@pytest.fixture()
def env(pg):  # noqa: F811
    setup = Setup(pg)
    setup.engine, setup.names = pg
    return setup


def _org(env) -> str:
    slug = f"pf5-{uuid.uuid4().hex[:8]}"
    return env.store.create_org(slug, f"People {slug}", "test").org_id


def _raw(env, sql: str) -> None:
    with env.engine.begin() as c:
        c.execute(text(sql.replace("{mkt}", f"{env.names.catalog}.{env.names.marketplace}")))


def _client(env, app, person, org) -> TestClient:
    token, _ = env.session(person, org)
    client = TestClient(app)
    client.cookies.set("lh_session", token)
    return client


def _inactive_admins(env, org, n) -> None:
    """``n`` org admins that do not count: suspended, invited, expired or revoked, in turn."""
    for i in range(n):
        kind = ("suspended", "invited", "expired", "revoked")[i % 4]
        person, binding = env.person(role=None if kind == "expired" else ORG_ADMIN_ROLE, org=org)
        if kind in ("suspended", "invited"):
            env.store.set_principal_status(person.principal_id, kind)
        elif kind == "expired":
            env.store.add_binding(
                person.principal_id,
                ORG_ADMIN_ROLE,
                Scope.org(org),
                "test",
                expires_at=env.store.clock() - timedelta(minutes=1),
            )
        else:
            env.store.revoke_binding(binding.binding_id, "test")


def _old_has_active_org_admin(env, org) -> bool:
    """What ``AccessAdmin.has_active_org_admin`` did before PF5: the admin bindings, then each admin."""
    now = env.store.clock()
    for b in env.store.bindings_in_scope(Scope.org(org)):
        if b.role == ORG_ADMIN_ROLE and b.effective(now):
            person = env.store.get_principal(b.principal_id)
            if person is not None and person.active:
                return True
    return False


# ------------------------------------------------------------------ statements per request
@pytest.mark.parametrize("inactive", [0, 10])
def test_a_people_page_takes_a_fixed_number_of_statements_whatever_the_number_of_admins(env, inactive):
    app = env.app()
    org = _org(env)
    _inactive_admins(env, org, inactive)
    admin, _ = env.person(role=ORG_ADMIN_ROLE, org=org)
    developer, _ = env.person(role="developer", org=org)
    for _ in range(12):
        env.person(role="developer", org=org)
    root = env.login(app, "platform-admin")
    counted = {}
    for name, client in (
        ("org admin", _client(env, app, admin, org)),
        ("developer", _client(env, app, developer, org)),
        ("superadmin", root),
    ):
        response = client.get(PAGE.format(org=org))
        statements = env.reads(lambda c=client: c.get(PAGE.format(org=org)))
        assert response.status_code == 200, (name, response.text)
        counted[name] = len(statements)
        assert not any("count(*) AS n FROM" in s and "GROUP BY" not in s for s in statements), (
            name
        )  # no search: no count
    # the session, the page, its bindings, the counts by status, the active-admin check (from 6, 7 and 10 locally);
    # a superadmin also lists the organizations when the session resolves (PF1), and the org comes from that list
    assert counted == {"org admin": 5, "developer": 5, "superadmin": 6}, counted


def test_a_search_adds_only_its_count(env):
    app = env.app()
    org = _org(env)
    admin, _ = env.person(role=ORG_ADMIN_ROLE, org=org)
    client = _client(env, app, admin, org)
    client.get(PAGE.format(org=org) + "&q=person")
    statements = env.reads(lambda: client.get(PAGE.format(org=org) + "&q=person"))
    assert len(statements) == 6 and sum("count(*) AS n FROM" in s and "GROUP BY" not in s for s in statements) == 1


def test_the_page_answers_as_before(env):
    app = env.app()
    org = _org(env)
    _inactive_admins(env, org, 4)
    admin, _ = env.person(role=ORG_ADMIN_ROLE, org=org)
    body = _client(env, app, admin, org).get(PAGE.format(org=org)).json()
    assert body["has_org_admin"] is True and body["manage"] == "org_admin"
    assert body["total"] == 5 and len(body["people"]) == 5
    assert body["counts"] == {"people": 5, "invited": 1, "suspended": 1}
    env.store.set_principal_status(admin.principal_id, "suspended")  # the last active admin is gone
    assert env.login(app, "platform-admin").get(PAGE.format(org=org)).json()["has_org_admin"] is False


# ------------------------------------------------------------------ the active-admin check
def test_the_active_admin_check_agrees_with_the_old_reads_in_every_case(env):
    other = _org(env)
    env.person(role=ORG_ADMIN_ROLE, org=other)  # another organization's admin never counts here
    cases = {}

    def case(name, make):
        org = _org(env)
        make(org)
        cases[name] = (env.store.has_active_org_admin(org, ORG_ADMIN_ROLE), _old_has_active_org_admin(env, org))

    case("nobody", lambda org: None)
    case("a developer only", lambda org: env.person(role="developer", org=org))
    case("an active admin", lambda org: env.person(role=ORG_ADMIN_ROLE, org=org))
    case("suspended, invited, expired, revoked", lambda org: _inactive_admins(env, org, 4))
    case(
        "after the inactive ones, an active one",
        lambda org: (_inactive_admins(env, org, 4), env.person(ORG_ADMIN_ROLE, org)),
    )
    case(
        "status 'disabled' (suspended, before revision 0035)",
        lambda org: _raw(
            env,
            f"UPDATE {{mkt}}.principal SET status = 'disabled' WHERE principal_id = '{env.person(ORG_ADMIN_ROLE, org)[0].principal_id}'",
        ),
    )
    case(
        "status '' (read as active by _status)",
        lambda org: _raw(
            env,
            f"UPDATE {{mkt}}.principal SET status = '' WHERE principal_id = '{env.person(ORG_ADMIN_ROLE, org)[0].principal_id}'",
        ),
    )
    case(
        "an admin binding that expires later",
        lambda org: env.store.add_binding(
            env.person(role=None, org=org)[0].principal_id,
            ORG_ADMIN_ROLE,
            Scope.org(org),
            "test",
            expires_at=env.store.clock() + timedelta(days=1),
        ),
    )
    assert cases == {
        "nobody": (False, False),
        "a developer only": (False, False),
        "an active admin": (True, True),
        "suspended, invited, expired, revoked": (False, False),
        "after the inactive ones, an active one": (True, True),
        "status 'disabled' (suspended, before revision 0035)": (False, False),
        "an admin binding that expires later": (True, True),
        "status '' (read as active by _status)": (True, True),
    }


def test_the_active_admin_check_is_one_statement_and_reread_after_an_access_write(env):
    from lighthouse_poc.access.request_scope import request_scope

    org = _org(env)
    admin, binding = env.person(role=ORG_ADMIN_ROLE, org=org)
    with request_scope():
        statements = env.reads(lambda: [env.store.has_active_org_admin(org, ORG_ADMIN_ROLE) for _ in range(3)])
        assert len(statements) == 1
        env.store.revoke_binding(binding.binding_id, "test")  # a write in the same request is seen at once
        assert env.store.has_active_org_admin(org, ORG_ADMIN_ROLE) is False


def test_the_last_admin_is_still_protected(env):
    from lighthouse_poc.access.errors import AccessError

    org = _org(env)
    admin, _ = env.person(role=ORG_ADMIN_ROLE, org=org)
    root = env.store.create_principal(email=f"r{uuid.uuid4().hex[:6]}@example.com", display_name="Root", email_key=None)
    env.store.add_binding(root.principal_id, "superadmin", Scope.platform(), "test")
    with pytest.raises(AccessError):
        env.admin.set_person_status(env.store.get_principal(root.principal_id), org, admin.principal_id, "suspended")
    assert env.store.get_principal(admin.principal_id).status == "active"


# ------------------------------------------------------------------ totals and counts
def test_totals_and_counts_equal_the_separate_counts_for_every_filter(env):
    org = _org(env)
    for status in ("active", "active", "invited", "suspended"):
        env.person(role="developer", org=org, status=status)
    legacy, _ = env.person(role="developer", org=org)
    _raw(env, f"UPDATE {{mkt}}.principal SET status = 'disabled' WHERE principal_id = '{legacy.principal_id}'")
    elsewhere = _org(env)
    guest, _ = env.person(role=None, org=elsewhere)  # home elsewhere, a role here: one of this org's people
    env.store.add_binding(guest.principal_id, "viewer", Scope.org(org), "test")
    for q in (None, "person", "zzz-nobody"):
        for status in (None, "active", "invited", "suspended"):
            rows, total, counts = env.store.people_page(org, 2, 0, q, status)
            assert total == env.store._count(env.store.q.people_count(org, q, status)), (q, status)
            assert counts == env.store.people_by_status(org)
            assert len(rows) == min(2, total)
