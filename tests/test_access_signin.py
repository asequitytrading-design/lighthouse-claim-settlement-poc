"""Sign-in (AC3, ADR-028): providers, sign-in service, sessions, CSRF, /auth and /api/me (offline)."""

import base64
import json
import logging
import shutil
import time
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import jwt
import pytest
from fastapi.testclient import TestClient

from lighthouse_poc.access import RoleCatalog
from lighthouse_poc.access.authorizer import Authorizer
from lighthouse_poc.access.memory_store import MemoryAccessStore
from lighthouse_poc.access.model import AccessMode
from lighthouse_poc.access.providers import (
    DatabricksAppsProvider,
    DevDirectory,
    DevPersonaProvider,
    IdentityRejected,
    OidcHeaderProvider,
    VerifiedIdentity,
    provider_for,
)
from lighthouse_poc.access.runtime import AccessRuntime
from lighthouse_poc.access.signin import SignInRefused, SignInService
from lighthouse_poc.api.app import create_app
from lighthouse_poc.api.services import AppServices
from lighthouse_poc.api.settings import AppSettings
from lighthouse_poc.config import PROJECT_ROOT, AccessConfig, load_profile
from lighthouse_poc.exceptions import ConfigurationError
from lighthouse_poc.sessions.store import SqliteSessionStore
from tests.access_people import in_second_org, with_two_orgs

LOG = logging.getLogger("test_access_signin")
DIRECTORY = DevDirectory.load()


class Clock:
    def __init__(self):
        self.now = datetime(2026, 12, 14, 9, 0, tzinfo=timezone.utc)

    def __call__(self):
        return self.now


def _runtime(mode="enforce", provider=None, clock=None, bootstrap=()):
    store = MemoryAccessStore(LOG, clock=clock or Clock())
    catalog = RoleCatalog.load()
    auth = Authorizer(catalog, store, mode=mode, audit=store, logger=LOG, clock=store.clock)
    from lighthouse_poc.access.admin import AccessAdmin

    provider = provider or DevPersonaProvider(DIRECTORY)
    seed = DIRECTORY if isinstance(provider, DevPersonaProvider) else None
    return AccessRuntime(
        AccessMode(mode),
        catalog,
        auth,
        provider,
        store,
        SignInService(store, auth, 8, 60, bootstrap),
        AccessAdmin(store, auth),
        seed,
        DIRECTORY.issuer if seed else None,
    )


def _client(runtime):
    profile = load_profile("local", env={})
    services = AppServices(
        profile,
        AppSettings(session_store="sqlite", sqlite_path=":memory:"),
        SqliteSessionStore(":memory:"),
        LOG,
        query=lambda sql: [],
    )
    services.access_runtime = runtime
    return TestClient(create_app(services))


def _login(client, persona):
    return client.post("/auth/dev/login", json={"persona": persona})


# ------------------------------------------------------------ dev sign-in
def test_providers_list_the_dev_personas():
    body = _client(_runtime()).get("/auth/providers").json()
    assert body["provider"] == "dev" and body["access_mode"] == "enforce"
    assert {"key": "ap-reviewer", "name": "Platform Team Reviewer", "title": None} in body["personas"]


def test_a_hidden_persona_is_not_offered_but_still_signs_in():
    client = _client(_runtime())
    assert "auditor" not in [p["key"] for p in client.get("/auth/providers").json()["personas"]]
    assert _login(client, "auditor").status_code == 200  # tests and scripts use the key


def test_dev_login_sets_a_session_and_me_reports_roles():
    client = _client(_runtime())
    response = _login(client, "ap-reviewer")
    assert response.status_code == 200
    cookie = response.headers.get_list("set-cookie")
    assert any(c.startswith("lh_session=") and "HttpOnly" in c and "SameSite=lax" in c for c in cookie)
    me = client.get("/api/me").json()
    assert me["signed_in"] and me["active_org"]["org_id"] == "agenticplatform"
    assert "prompt.version.approve" in me["permissions"]["all"] and me["roles"] == ["reviewer@org"]
    assert me["principal"]["display_name"] == "Platform Team Reviewer"


def test_a_person_with_roles_in_several_orgs_can_switch_between_them():
    runtime = _runtime()
    client = _client(runtime)
    first = _login(client, "gb-developer").json()
    in_second_org(runtime.store, first["principal"]["principal_id"])  # held before UM2: kept
    me = _login(client, "gb-developer").json()
    assert {o["org_id"] for o in me["orgs"]} == {"agenticplatform", "group-benefits"}
    assert me["active_org"]["org_id"] == "agenticplatform" and me["roles"] == ["viewer@org"]
    switched = client.post(
        "/api/me/org", json={"org_id": "group-benefits"}, headers={"x-lighthouse-csrf": client.cookies.get("lh_csrf")}
    ).json()
    assert switched["active_org"]["org_id"] == "group-benefits" and switched["roles"] == ["developer@org"]
    assert client.get("/api/me").json()["active_org"]["org_id"] == "group-benefits"  # kept in the session
    refused = client.post(
        "/api/me/org", json={"org_id": "dental"}, headers={"x-lighthouse-csrf": client.cookies.get("lh_csrf")}
    )
    assert refused.status_code == 403 and refused.json()["detail"]["code"] == "no_org_access"


def test_a_group_of_another_org_than_the_home_gives_nothing_and_is_recorded():
    """UM-D10: groups never move a person, nor put them in a second organization. A new person whose groups map to
    two organizations gets one home (Platform Team when it is one of them, the rule of revision 0035)."""
    runtime = _runtime(provider=DevPersonaProvider(with_two_orgs(DIRECTORY)))
    client = _client(runtime)
    me = _login(client, "gb-developer").json()
    assert [o["org_id"] for o in me["orgs"]] == ["agenticplatform"] and me["roles"] == ["viewer@org"]
    pid = me["principal"]["principal_id"]
    assert runtime.store.get_principal(pid).home_org_id == "agenticplatform"
    assert any(
        e["reason"] == "other_org" and e["outcome"] == "deny" and e["org_id"] == "group-benefits"
        for e in runtime.store.events
    )
    runtime.store.set_home_org(pid, "group-benefits")  # their home is elsewhere: the next sign-in
    runtime.store.revoke_binding(runtime.store.bindings_for(pid)[0].binding_id, "test")
    again = _login(client, "gb-developer").json()
    assert [o["org_id"] for o in again["orgs"]] == ["group-benefits"]


def test_the_group_benefits_developer_works_in_group_benefits_only():
    me = _login(_client(_runtime()), "gb-developer").json()
    assert [o["org_id"] for o in me["orgs"]] == ["group-benefits"] and me["roles"] == ["developer@org"]


def test_superadmin_sees_every_org():
    me = _login(_client(_runtime()), "platform-admin").json()
    assert me["platform_roles"] == ["superadmin"] and len(me["orgs"]) == 2
    assert "org.create" in me["permissions"]["all"] and "prompt.version.approve" in me["permissions"]["all"]  # ADR-045


def test_person_without_a_role_is_refused_politely():
    response = _login(_client(_runtime()), "no-access")
    assert response.status_code == 403 and response.json()["detail"]["code"] == "sign_in_refused"


def test_logout_ends_the_session():
    client = _client(_runtime())
    _login(client, "ap-admin")
    client.post("/auth/logout")
    assert client.get("/api/me").json()["signed_in"] is False


def test_csrf_is_required_for_changes_once_access_is_on():
    client = _client(_runtime("enforce"))
    _login(client, "platform-admin")
    blocked = client.post("/api/me/org", json={"org_id": "group-benefits"})
    assert blocked.status_code == 403 and blocked.json()["detail"]["code"] == "csrf_failed"
    off = _client(_runtime("off"))
    _login(off, "platform-admin")
    assert off.post("/api/me/org", json={"org_id": "group-benefits"}).status_code == 200


def test_sessions_end_when_idle_expired_or_disabled():
    clock = Clock()
    runtime = _runtime(clock=clock)
    client = _client(runtime)
    _login(client, "ap-admin")
    clock.now += timedelta(minutes=30)
    assert client.get("/api/me").json()["signed_in"]  # used: idle timer restarts
    clock.now += timedelta(minutes=61)
    assert not client.get("/api/me").json()["signed_in"]  # idle too long
    _login(client, "ap-admin")
    clock.now += timedelta(hours=9)
    assert not client.get("/api/me").json()["signed_in"]  # absolute lifetime
    me = _login(client, "ap-admin").json()
    runtime.store.set_principal_active(me["principal"]["principal_id"], False)
    assert not client.get("/api/me").json()["signed_in"]


def test_dev_login_only_from_this_computer():
    client = _client(_runtime())
    assert (
        client.post(
            "/auth/dev/login", json={"persona": "ap-admin"}, headers={"x-forwarded-for": "203.0.113.9"}
        ).status_code
        == 404
    )


def test_dev_login_is_not_offered_by_other_providers():
    client = _client(_runtime(provider=DatabricksAppsProvider("https://w")))
    assert _login(client, "ap-admin").status_code == 404


# ------------------------------------------------------- sign-in service
def test_group_roles_follow_the_groups_and_manual_roles_stay():
    runtime = _runtime()
    runtime.ensure_directory()
    service, store = runtime.signin, runtime.store
    first = VerifiedIdentity(DIRECTORY.issuer, "dev:x", "dev", "x@corp.example", "X", ("lh-ap-reviewers",))
    _, ctx = service.sign_in(first)
    pid = ctx.principal.principal_id
    from lighthouse_poc.access import Scope

    store.add_binding(pid, "viewer", Scope.org("group-benefits"), "admin")  # manual grant
    service.sign_in(VerifiedIdentity(DIRECTORY.issuer, "dev:x", "dev", "x@corp.example", "X", ("lh-ap-developers",)))
    roles = sorted((b.role, b.scope.id, b.source) for b in store.bindings_for(pid))
    assert roles == [("developer", "agenticplatform", "idp_group"), ("viewer", "group-benefits", "manual")]
    assert any(e["action"] == "revoke" and e["reason"] == "idp_group" for e in store.events)


def test_identity_is_keyed_on_issuer_and_subject_not_email():
    runtime = _runtime()
    runtime.ensure_directory()
    a = VerifiedIdentity(DIRECTORY.issuer, "dev:a", "dev", "same@corp.example", "A", ("lh-ap-viewers",))
    b = VerifiedIdentity("https://other-idp", "dev:a", "oidc", "same@corp.example", "B", ())
    _, ctx = runtime.signin.sign_in(a)
    with pytest.raises(SignInRefused):
        runtime.signin.sign_in(b)  # a different person: no roles
    assert runtime.store.find_by_identity("https://other-idp", "dev:a").principal_id != ctx.principal.principal_id


def test_bootstrap_superadmin_by_email_only_once():
    runtime = _runtime(bootstrap=("email:first@corp.example",))
    first = VerifiedIdentity("https://idp", "s1", "oidc", "first@corp.example", "First", ())
    _, ctx = runtime.signin.sign_in(first)
    assert ctx.platform_roles == ("superadmin",)
    later = _runtime(bootstrap=("email:first@corp.example",))
    later.store.add_binding(
        "someone", "superadmin", __import__("lighthouse_poc.access", fromlist=["Scope"]).Scope.platform(), "x"
    )
    with pytest.raises(SignInRefused):
        later.signin.sign_in(first)  # a superadmin exists: no bootstrap


# ---------------------------------------------------------- header providers
def test_databricks_apps_headers_sign_in_only_when_access_is_on():
    on = _client(_runtime("audit", provider=DatabricksAppsProvider("https://w")))
    response = on.get("/api/me", headers={"x-forwarded-email": "nobody@corp.example", "x-forwarded-user": "42"})
    assert response.status_code == 200 and response.json()["signed_in"] is False  # no role: refused, page still loads
    off = _client(_runtime("off", provider=DatabricksAppsProvider("https://w")))
    assert off.get("/api/me", headers={"x-forwarded-email": "a@corp.example"}).json()["signed_in"] is False


def test_databricks_apps_user_with_a_role_gets_a_session_cookie():
    runtime = _runtime("audit", provider=DatabricksAppsProvider("https://w"))
    pid = runtime.store.create_principal(email="lead@corp.example").principal_id
    runtime.store.link_identity("databricks:https://w", "42", pid, "databricks_apps")
    from lighthouse_poc.access import Scope

    runtime.store.add_binding(pid, "org_admin", Scope.org("agenticplatform"), "seed")
    client = _client(runtime)
    response = client.get("/api/me", headers={"x-forwarded-email": "lead@corp.example", "x-forwarded-user": "42"})
    assert response.json()["signed_in"] and "lh_session" in response.cookies


def _alb_token(key, claims, alg="ES256", kid="k1"):
    import jwt

    return jwt.encode(claims, key, algorithm=alg, headers={"kid": kid, "signer": "arn:alb"})


def _ec_keys():
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    private = ec.generate_private_key(ec.SECP256R1())
    public = (
        private.public_key()
        .public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
        .decode()
    )
    return private, public


def test_alb_oidc_token_is_verified():
    private, public = _ec_keys()
    provider = OidcHeaderProvider("groups", "eu-west-1", key_fetcher=lambda kid: public, expected_signer="arn:alb")
    claims = {
        "sub": "u1",
        "email": "u1@corp.example",
        "iss": "https://login.idp.example",
        "groups": ["gb-reviewers"],
        "exp": int(time.time()) + 60,
    }
    identity = provider.from_headers({"x-amzn-oidc-data": _alb_token(private, claims)})
    assert (identity.issuer, identity.subject, identity.groups) == (
        "https://login.idp.example",
        "u1",
        ("gb-reviewers",),
    )
    other, _ = _ec_keys()
    with pytest.raises(IdentityRejected):
        provider.from_headers({"x-amzn-oidc-data": _alb_token(other, claims)})  # wrong key
    with pytest.raises(IdentityRejected):
        provider.from_headers({"x-amzn-oidc-data": _alb_token(private, {**claims, "exp": int(time.time()) - 5})})
    with pytest.raises(IdentityRejected):
        provider.from_headers({"x-amzn-oidc-data": _alb_token("secret" * 8, claims, alg="HS256")})


def test_plain_headers_are_ignored_unless_the_proxy_is_trusted():
    headers = {"x-auth-request-email": "a@corp.example", "x-auth-request-groups": "g1,g2"}
    assert OidcHeaderProvider().from_headers(headers) is None
    identity = OidcHeaderProvider(trust_unsigned=True).from_headers(headers)
    assert identity.subject == "a@corp.example" and identity.groups == ("g1", "g2")


def test_spoofed_alb_header_is_refused_with_a_notice():
    _, public = _ec_keys()
    runtime = _runtime(
        "enforce", provider=OidcHeaderProvider(expected_signer="arn:alb", key_fetcher=lambda kid: public)
    )
    forged = "e30." + base64.urlsafe_b64encode(json.dumps({"sub": "admin"}).encode()).decode().rstrip("=") + ".x"
    response = _client(runtime).get("/api/models", headers={"x-amzn-oidc-data": forged})
    assert response.status_code == 401 and response.json()["detail"]["code"] == "identity_rejected"


# ------------------------------------------------------------------ config
def test_dev_provider_is_refused_outside_local_profiles():
    profile = load_profile("databricks", env={"DATABRICKS_HOST": "https://h"})
    profile = replace(profile, platform=replace(profile.platform, identity="dev"))
    with pytest.raises(ConfigurationError, match="local profiles only"):
        provider_for(profile)


def test_access_on_without_a_store_is_a_configuration_error():
    from dataclasses import replace

    profile = load_profile("local", env={})
    profile = replace(profile, access=replace(profile.access, mode="enforce"))
    with pytest.raises(ConfigurationError, match="needs a platform store"):
        AccessRuntime.build(profile, None, LOG)
    dev = replace(profile, access=replace(profile.access, mode="enforce", identity="dev"))
    assert AccessRuntime.build(dev, None, LOG).available  # dev sign-in in memory


# ---------------------------------------------------------- local display names (X-33)
def test_local_display_names_replace_the_name_and_keep_what_the_person_is(tmp_path):
    names = tmp_path / "names.yaml"
    names.write_text("ap-developer: Test Name\n", encoding="utf-8")
    people = DevDirectory.load().with_names(names)
    named, other = people.persona("ap-developer"), people.persona("ap-reviewer")
    assert (named.name, named.title, named.groups) == ("Test Name", "Platform Team Developer", ("lh-ap-developers",))
    assert (other.name, other.title) == ("Platform Team Reviewer", None)
    assert DevPersonaProvider(people).identify("ap-developer").display_name == "Test Name"


def test_a_wrong_display_name_file_is_refused(tmp_path):
    with pytest.raises(ConfigurationError, match="not found"):
        DevDirectory.load().with_names(tmp_path / "missing.yaml")
    names = tmp_path / "names.yaml"
    names.write_text("ap-develper: Test Name\n", encoding="utf-8")
    with pytest.raises(ConfigurationError, match="ap-develper"):
        DevDirectory.load().with_names(names)


def test_local_organizations_follow_the_name_in_the_file():
    """X-39: renamed in the personas file -> renamed in a database that already has them; the ID stays."""
    store = MemoryAccessStore()
    store.create_org("group-benefits", "Old name", "dev-directory")
    runtime = AccessRuntime.__new__(AccessRuntime)
    runtime.__dict__.update(
        _seeded=False,
        store=store,
        seed_issuer="i",
        seed=SimpleNamespace(organizations=(("group-benefits", "Benefits Team"),), group_mappings=()),
    )
    runtime.ensure_directory()
    assert store.get_org("group-benefits").name == "Benefits Team"


# ------------------------------------------------------------------ only the named load balancer (X-74)
def _claims() -> dict:
    return {"sub": "u1", "email": "u1@corp.example", "exp": int(time.time()) + 60}


@pytest.mark.parametrize("signer", ["arn:another-alb", None])
def test_a_validly_signed_token_of_another_load_balancer_is_refused(signer):
    private, public = _ec_keys()
    fetched = []
    provider = OidcHeaderProvider(expected_signer="arn:alb", key_fetcher=lambda kid: fetched.append(kid) or public)
    header = {"kid": "k1", **({"signer": signer} if signer else {})}
    token = jwt.encode(_claims(), private, algorithm="ES256", headers=header)
    with pytest.raises(IdentityRejected, match="unexpected load balancer"):
        provider.from_headers({"x-amzn-oidc-data": token})
    assert not fetched  # refused before any key is asked for


@pytest.mark.parametrize("trust_unsigned", [False, True])
def test_without_a_named_load_balancer_no_token_signs_anyone_in(trust_unsigned):
    private, public = _ec_keys()
    provider = OidcHeaderProvider(trust_unsigned=trust_unsigned, key_fetcher=lambda kid: public)
    with pytest.raises(IdentityRejected, match="no trusted load balancer"):
        provider.from_headers({"x-amzn-oidc-data": _alb_token(private, _claims())})


def _header_profile(mode: str, **access):
    profile = load_profile("databricks", env={"DATABRICKS_HOST": "https://h"})
    return replace(
        profile,
        platform=replace(profile.platform, identity="oidc_header"),
        access=AccessConfig(mode=mode, alb_region="eu-west-1", **access),
    )


@pytest.mark.parametrize("mode", ["audit", "enforce"])
def test_header_sign_in_does_not_start_without_the_load_balancer_named(mode):
    with pytest.raises(ConfigurationError, match="access.alb_arn"):
        provider_for(_header_profile(mode))
    with pytest.raises(ConfigurationError, match="access.alb_arn"):
        AccessRuntime.build(_header_profile(mode), None, logging.getLogger("test"))


def test_the_named_load_balancer_reaches_the_provider():
    assert provider_for(_header_profile("enforce", alb_arn="arn:alb")).expected_signer == "arn:alb"


def test_no_load_balancer_is_needed_when_nothing_verifies_tokens():
    assert provider_for(_header_profile("off")).expected_signer is None
    assert provider_for(_header_profile("enforce", trust_unsigned_headers=True)).expected_signer is None


def test_the_load_balancer_setting_is_read_from_the_profile(tmp_path):
    (tmp_path / "behind-alb.yaml").write_text("extends: local-postgres\naccess:\n  alb_arn: ${LIGHTHOUSE_ALB_ARN:-}\n")
    shutil.copytree(PROJECT_ROOT / "config" / "profiles", tmp_path, dirs_exist_ok=True)
    loaded = load_profile("behind-alb", env={"LIGHTHOUSE_ALB_ARN": "arn:alb"}, profile_dir=tmp_path)
    assert loaded.access.alb_arn == "arn:alb"


# ------------------------------------------------ the request that starts a session is checked too (X-75)
PROXY_USER = {"x-forwarded-email": "lead@corp.example", "x-forwarded-user": "42"}


def _proxy_runtime(mode: str) -> AccessRuntime:
    from lighthouse_poc.access import Scope

    runtime = _runtime(mode, provider=DatabricksAppsProvider("https://w"))
    pid = runtime.store.create_principal(email="lead@corp.example").principal_id
    runtime.store.link_identity("databricks:https://w", "42", pid, "databricks_apps")
    second = runtime.store.create_org("group-benefits", "Benefits Team", "seed")
    for org in ("agenticplatform", second.org_id):
        runtime.store.add_binding(pid, "org_admin", Scope.org(org), "seed")
    return runtime


@pytest.mark.parametrize("mode", ["audit", "enforce"])
def test_a_change_on_the_request_that_starts_a_session_is_refused_and_can_be_sent_again(mode):
    client = _client(_proxy_runtime(mode))
    # what another site can make a browser send: the proxy adds who it is, but there is no session and no token
    first = client.post("/api/me/org", json={"org_id": "group-benefits"}, headers=PROXY_USER)
    assert first.status_code == 403 and first.json()["detail"]["code"] == "csrf_failed"
    assert client.cookies.get("lh_session") and client.cookies.get("lh_csrf")
    assert client.get("/api/me", headers=PROXY_USER).json()["active_org"]["org_id"] == "agenticplatform"
    again = client.post(
        "/api/me/org",
        json={"org_id": "group-benefits"},
        headers={**PROXY_USER, "x-lighthouse-csrf": client.cookies.get("lh_csrf")},
    )
    assert again.status_code == 200 and again.json()["active_org"]["org_id"] == "group-benefits"


def test_a_token_sent_without_a_session_does_not_pass():
    client = _client(_proxy_runtime("enforce"))
    client.cookies.set("lh_csrf", "planted")
    headers = {**PROXY_USER, "x-lighthouse-csrf": "planted"}
    response = client.post("/api/me/org", json={"org_id": "group-benefits"}, headers=headers)
    assert response.status_code == 403 and response.json()["detail"]["code"] == "csrf_failed"


def test_reading_on_the_first_request_and_changes_with_access_off_are_unchanged():
    client = _client(_proxy_runtime("enforce"))
    assert client.get("/api/me", headers=PROXY_USER).json()["signed_in"]
    off = _client(_proxy_runtime("off"))
    assert off.post("/api/me/org", json={"org_id": "group-benefits"}, headers=PROXY_USER).status_code != 403
