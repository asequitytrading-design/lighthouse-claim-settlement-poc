"""Native OIDC sign-in (AC4, ADR-028): PKCE, state, nonce, ID-token checks, callback, Keycloak e2e."""

import logging
import os
import re
import time
from html import unescape
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

from lighthouse_poc.access import RoleCatalog
from lighthouse_poc.access.admin import AccessAdmin
from lighthouse_poc.access.authorizer import Authorizer
from lighthouse_poc.access.keycloak_realm import CLIENT_ID, LOCAL_SECRET, render
from lighthouse_poc.access.memory_store import MemoryAccessStore
from lighthouse_poc.access.model import AccessMode
from lighthouse_poc.access.oidc import OidcProvider, OidcSettings, SignedCookie, safe_next
from lighthouse_poc.access.providers import DevDirectory, IdentityRejected
from lighthouse_poc.access.runtime import AccessRuntime
from lighthouse_poc.access.signin import SignInService
from lighthouse_poc.api.app import create_app
from lighthouse_poc.api.services import AppServices
from lighthouse_poc.api.settings import AppSettings
from lighthouse_poc.config import PROJECT_ROOT, load_profile
from lighthouse_poc.sessions.store import SqliteSessionStore

LOG = logging.getLogger("test_access_oidc")
ISSUER = "https://idp.corp.example/realms/lh"
DIRECTORY = DevDirectory.load()


def _rsa():
    from cryptography.hazmat.primitives.asymmetric import rsa

    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


class FakeIdP:
    """Discovery, token endpoint and JWKS of an IdP that signs ID tokens with ``key``."""

    def __init__(self, key, claims=None):
        self.key, self.extra, self.last_form, self.status = key, claims or {}, None, 200
        self.nonce = None

    def get(self, url):
        assert url == f"{ISSUER}/.well-known/openid-configuration"
        return SimpleNamespace(
            status_code=200,
            raise_for_status=lambda: None,
            json=lambda: {
                "issuer": ISSUER,
                "authorization_endpoint": f"{ISSUER}/auth",
                "token_endpoint": f"{ISSUER}/token",
                "jwks_uri": f"{ISSUER}/certs",
            },
        )

    def post(self, url, data, headers):
        import jwt

        self.last_form = data
        now = int(time.time())
        claims = {
            "iss": ISSUER,
            "aud": CLIENT_ID,
            "sub": "kc-123",
            "iat": now,
            "exp": now + 300,
            "nonce": self.nonce,
            "email": "ap.reviewer@corp.example",
            "name": "AP Reviewer",
            "groups": ["/lh-ap-reviewers"],
            **self.extra,
        }
        token = jwt.encode(claims, self.key, algorithm="RS256", headers={"kid": "k1"})
        return SimpleNamespace(status_code=self.status, json=lambda: {"id_token": token, "access_token": "x"})


def _provider(idp_key, signing_key=None, claims=None):
    idp = FakeIdP(signing_key or idp_key, claims)
    public = idp_key.public_key()
    provider = OidcProvider(
        OidcSettings(ISSUER, CLIENT_ID, "s3cret", "http://localhost:8787/auth/callback"),
        http=idp,
        cookie=SignedCookie(b"k" * 32),
        jwks_client_factory=lambda uri: SimpleNamespace(
            get_signing_key_from_jwt=lambda token: SimpleNamespace(key=public)
        ),
    )
    return provider, idp


def _start(provider, idp, next_path="/prompts"):
    url, cookie = provider.authorization_url(next_path)
    query = {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}
    idp.nonce = query["nonce"]
    return query, cookie


def test_authorization_url_uses_pkce_state_and_nonce():
    provider, idp = _provider(_rsa())
    query, cookie = _start(provider, idp)
    assert query["code_challenge_method"] == "S256" and query["response_type"] == "code"
    assert query["client_id"] == CLIENT_ID and query["scope"] == "openid email profile"
    pending = provider.cookie.loads(cookie)
    assert pending["state"] == query["state"] and pending["next"] == "/prompts"
    import base64
    import hashlib

    expected = base64.urlsafe_b64encode(hashlib.sha256(pending["verifier"].encode()).digest()).decode().rstrip("=")
    assert query["code_challenge"] == expected


def test_callback_exchanges_the_code_with_the_verifier_and_returns_groups():
    provider, idp = _provider(_rsa())
    query, cookie = _start(provider, idp)
    identity, next_path = provider.complete("code-1", query["state"], cookie)
    assert idp.last_form["code_verifier"] == provider.cookie.loads(cookie)["verifier"]
    assert idp.last_form["client_secret"] == "s3cret" and idp.last_form["code"] == "code-1"
    assert (identity.issuer, identity.subject, identity.groups) == (ISSUER, "kc-123", ("lh-ap-reviewers",))
    assert next_path == "/prompts"


@pytest.mark.parametrize("case", ["state", "nonce", "audience", "issuer", "signature", "expired", "cookie"])
def test_callback_refuses_anything_that_does_not_verify(case):
    key = _rsa()
    claims = {
        "nonce": {"nonce": "other"},
        "audience": {"aud": "someone-else"},
        "issuer": {"iss": "https://evil"},
        "expired": {"exp": int(time.time()) - 120, "iat": int(time.time()) - 400},
    }.get(case)
    provider, idp = _provider(key, signing_key=_rsa() if case == "signature" else None, claims=claims)
    query, cookie = _start(provider, idp)
    state = "forged" if case == "state" else query["state"]
    if case == "cookie":
        cookie = cookie[:-3] + ("AAA" if not cookie.endswith("AAA") else "BBB")
    with pytest.raises(IdentityRejected):
        provider.complete("code-1", state, cookie)


def test_pending_sign_in_expires():
    clock = [1000.0]
    cookie = SignedCookie(b"k" * 32, clock=lambda: clock[0])
    value = cookie.dumps({"state": "s"})
    clock[0] += 601
    with pytest.raises(IdentityRejected, match="too long"):
        cookie.loads(value)


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("/evals?x=1", "/evals?x=1"),
        ("https://evil.example", "/"),
        ("//evil.example", "/"),
        ("/\\evil", "/"),
        (None, "/"),
    ],
)
def test_return_path_stays_on_this_app(raw, expected):
    assert safe_next(raw) == expected


def _client(provider):
    store = MemoryAccessStore(LOG)
    auth = Authorizer(RoleCatalog.load(), store, mode="enforce", audit=store, logger=LOG)
    runtime = AccessRuntime(
        AccessMode.ENFORCE,
        auth.catalog,
        auth,
        provider,
        store,
        SignInService(store, auth),
        AccessAdmin(store, auth),
        DIRECTORY,
        provider.settings.issuer,
    )
    services = AppServices(
        load_profile("local", env={}),
        AppSettings(session_store="sqlite", sqlite_path=":memory:"),
        SqliteSessionStore(":memory:"),
        LOG,
        query=lambda sql: [],
    )
    services.access_runtime = runtime
    return TestClient(create_app(services), follow_redirects=False)


def test_login_and_callback_routes_sign_the_person_in():
    provider, idp = _provider(_rsa())
    client = _client(provider)
    response = client.get("/auth/login", params={"next": "/evals"})
    assert response.status_code == 302 and response.headers["location"].startswith(f"{ISSUER}/auth?")
    query = {k: v[0] for k, v in parse_qs(urlparse(response.headers["location"]).query).items()}
    idp.nonce = query["nonce"]
    done = client.get("/auth/callback", params={"code": "c", "state": query["state"]})
    assert done.status_code == 302 and done.headers["location"] == "/evals"
    me = client.get("/api/me").json()
    assert (
        me["signed_in"] and me["roles"] == ["reviewer@org"] and me["principal"]["email"] == "ap.reviewer@corp.example"
    )


def test_failed_callback_goes_to_the_sign_in_page_with_a_notice_code():
    provider, idp = _provider(_rsa())
    client = _client(provider)
    client.get("/auth/login")
    done = client.get("/auth/callback", params={"code": "c", "state": "forged"})
    assert done.status_code == 302 and done.headers["location"].startswith("/signin?error=identity_rejected&reference=")
    assert client.get("/api/me").json()["signed_in"] is False


def test_oidc_config_needs_issuer_client_and_redirect():
    from lighthouse_poc.exceptions import ConfigurationError

    with pytest.raises(ConfigurationError, match="oidc_issuer"):
        OidcProvider.from_config(SimpleNamespace(oidc_issuer=None, oidc_client_id="c", oidc_redirect_uri="r"))


@pytest.mark.skipif(
    (PROJECT_ROOT / "RELEASE_NOTES.md").exists(),
    reason="repository only: the client package has no local sign-in server",
)
def test_committed_keycloak_realm_matches_the_personas():
    committed = (PROJECT_ROOT / "keycloak" / "lighthouse-realm.json").read_text(encoding="utf-8")
    assert committed == render(), (
        "regenerate: python -m lighthouse_poc.access.keycloak_realm > keycloak/lighthouse-realm.json"
    )


# ----------------------------------------------------------- Keycloak end to end
@pytest.mark.keycloak
@pytest.mark.skipif(
    not os.environ.get("LIGHTHOUSE_TEST_KEYCLOAK"),
    reason="set LIGHTHOUSE_TEST_KEYCLOAK=1 with docker compose up -d keycloak",
)
def test_sign_in_through_the_local_keycloak(monkeypatch):
    import httpx

    monkeypatch.setenv("LIGHTHOUSE_OIDC_CLIENT_SECRET", LOCAL_SECRET)
    profile = load_profile("local-oidc", env=dict(os.environ))
    provider = OidcProvider.from_config(profile.access)
    client = _client(provider)
    start = client.get("/auth/login", params={"next": "/review"})
    browser = httpx.Client(follow_redirects=True, timeout=20)
    page = browser.get(start.headers["location"])
    action = unescape(re.search(r'<form[^>]*action="([^"]+)"', page.text).group(1))
    # Keycloak marks its cookies Secure; browsers treat localhost as secure, httpx does not: forward them
    jar = "; ".join(f"{c.name}={c.value}" for c in browser.cookies.jar)
    back = browser.post(
        action,
        data={"username": "ap-reviewer", "password": LOCAL_SECRET},
        headers={"Cookie": jar},
        follow_redirects=False,
    )
    assert back.status_code == 302, "Keycloak refused the persona's password"
    callback = urlparse(back.headers["location"])
    assert callback.path == "/auth/callback"
    done = client.get(f"/auth/callback?{callback.query}")
    assert done.status_code == 302 and done.headers["location"] == "/review"
    me = client.get("/api/me").json()
    assert me["signed_in"] and me["active_org"]["org_id"] == "agenticplatform" and me["roles"] == ["reviewer@org"]
    assert me["principal"]["email"] == "ap.reviewer@corp.example"
