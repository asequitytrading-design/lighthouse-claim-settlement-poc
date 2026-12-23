"""Native OpenID Connect sign-in: Authorization Code + PKCE (ADR-028, item AC4).

The primary provider on AWS (the app on ECS/EKS talks to the enterprise IdP directly): Keycloak
locally, Entra ID or Okta at the client. Only configuration changes between them.

    /auth/login     -> redirect to the IdP's authorization endpoint with state, nonce and a PKCE
                       challenge; the pending login (state, nonce, verifier, return path) goes into a
                       short-lived HMAC-signed cookie, so any app replica can finish it
    /auth/callback  -> check state against the cookie, exchange the code (with the verifier) at the
                       token endpoint, verify the ID token against the issuer's JWKS (signature,
                       issuer, audience, expiry, nonce), return a VerifiedIdentity

Tokens are never logged or stored; only the verified claims leave this module.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from dataclasses import dataclass
from typing import Any, Callable, Mapping
from urllib.parse import urlencode

from ..exceptions import ConfigurationError
from ..logging_config import get_logger
from .providers import IdentityProvider, IdentityRejected, VerifiedIdentity, _verified

LOG = get_logger("lighthouse_poc.access.oidc")
PENDING_TTL = 600  # seconds a sign-in may take at the IdP
SECRET_ENV = "LIGHTHOUSE_SESSION_SECRET"


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def safe_next(path: str | None) -> str:
    """Only a path on this app (no scheme, no host, no protocol-relative //) may be returned to."""
    if not path or not path.startswith("/") or path.startswith("//") or "\\" in path:
        return "/"
    return path[:512]


class SignedCookie:
    """A small JSON payload with an expiry, HMAC-SHA256 signed (integrity, not secrecy)."""

    def __init__(self, key: bytes, clock: Callable[[], float] = time.time):
        self.key, self.clock = key, clock

    def dumps(self, payload: Mapping[str, Any], ttl: int = PENDING_TTL) -> str:
        body = _b64(json.dumps({**payload, "exp": int(self.clock()) + ttl}, separators=(",", ":")).encode())
        return f"{body}.{_b64(hmac.new(self.key, body.encode(), hashlib.sha256).digest())}"

    def loads(self, value: str | None) -> dict:
        try:
            body, sig = (value or "").rsplit(".", 1)
            expected = _b64(hmac.new(self.key, body.encode(), hashlib.sha256).digest())
            if not hmac.compare_digest(sig, expected):
                raise IdentityRejected("sign-in state cookie signature mismatch")
            data = json.loads(_unb64(body))
        except IdentityRejected:
            raise
        except Exception as exc:
            raise IdentityRejected("sign-in state cookie unreadable") from exc
        if int(data.get("exp", 0)) < self.clock():
            raise IdentityRejected("sign-in took too long; please start again")
        return data


def session_secret() -> bytes:
    """The key for signed cookies: LIGHTHOUSE_SESSION_SECRET (secret store on AWS / Databricks), else
    a per-process random key (fine for one local process; several replicas need the shared secret)."""
    value = os.environ.get(SECRET_ENV, "")
    if value:
        return value.encode()
    LOG.warning("session_secret_ephemeral", extra={"error_category": "config"})
    return secrets.token_bytes(32)


@dataclass(frozen=True)
class OidcSettings:
    issuer: str
    client_id: str
    client_secret: str | None
    redirect_uri: str
    scopes: str = "openid email profile"
    groups_claim: str = "groups"


class OidcProvider(IdentityProvider):
    key = "oidc"
    interactive = True
    STATE_COOKIE = "lh_oidc"

    def __init__(
        self,
        settings: OidcSettings,
        http: Any = None,
        cookie: SignedCookie | None = None,
        jwks_client_factory: Callable[[str], Any] | None = None,
    ):
        self.settings = settings
        self._http = http
        self.cookie = cookie or SignedCookie(session_secret())
        self._jwks_factory = jwks_client_factory
        self._metadata: dict | None = None
        self._jwks: Any = None

    @classmethod
    def from_config(cls, access) -> "OidcProvider":
        missing = [k for k in ("oidc_issuer", "oidc_client_id", "oidc_redirect_uri") if not getattr(access, k, None)]
        if missing:
            raise ConfigurationError(f"platform.identity oidc needs access.{', access.'.join(missing)}")
        secret_env = getattr(access, "oidc_client_secret_env", None)
        secret = os.environ.get(secret_env) if secret_env else None
        if secret_env and not secret:
            raise ConfigurationError(f"access.oidc_client_secret_env names {secret_env}, which is not set")
        return cls(
            OidcSettings(
                access.oidc_issuer.rstrip("/"),
                access.oidc_client_id,
                secret,
                access.oidc_redirect_uri,
                access.oidc_scopes,
                access.groups_claim,
            )
        )

    # ------------------------------------------------------------- discovery
    @property
    def http(self):
        if self._http is None:
            import httpx

            self._http = httpx.Client(timeout=10.0)
        return self._http

    def metadata(self) -> dict:
        if self._metadata is None:
            response = self.http.get(f"{self.settings.issuer}/.well-known/openid-configuration")
            response.raise_for_status()
            data = response.json()
            if data.get("issuer", "").rstrip("/") != self.settings.issuer:
                raise ConfigurationError("the IdP's discovery document names a different issuer")
            self._metadata = data
        return self._metadata

    def _jwks_client(self):
        if self._jwks is None:
            uri = self.metadata()["jwks_uri"]
            if self._jwks_factory:
                self._jwks = self._jwks_factory(uri)
            else:
                import jwt

                self._jwks = jwt.PyJWKClient(uri, cache_keys=True, lifespan=3600)
        return self._jwks

    # --------------------------------------------------------------- login
    def authorization_url(self, next_path: str | None = None) -> tuple[str, str]:
        state, nonce, verifier = secrets.token_urlsafe(24), secrets.token_urlsafe(24), secrets.token_urlsafe(48)
        challenge = _b64(hashlib.sha256(verifier.encode()).digest())
        query = {
            "response_type": "code",
            "client_id": self.settings.client_id,
            "redirect_uri": self.settings.redirect_uri,
            "scope": self.settings.scopes,
            "state": state,
            "nonce": nonce,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
        url = f"{self.metadata()['authorization_endpoint']}?{urlencode(query)}"
        pending = self.cookie.dumps(
            {"state": state, "nonce": nonce, "verifier": verifier, "next": safe_next(next_path)}
        )
        return url, pending

    def complete(self, code: str | None, state: str | None, pending_cookie: str | None) -> tuple[VerifiedIdentity, str]:
        """The verified identity and the path to return to."""
        pending = self.cookie.loads(pending_cookie)
        if not code or not state or not hmac.compare_digest(str(state), str(pending.get("state", ""))):
            raise IdentityRejected("sign-in state does not match")
        form = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": self.settings.redirect_uri,
            "client_id": self.settings.client_id,
            "code_verifier": pending["verifier"],
        }
        if self.settings.client_secret:
            form["client_secret"] = self.settings.client_secret
        try:
            response = self.http.post(
                self.metadata()["token_endpoint"], data=form, headers={"Accept": "application/json"}
            )
        except Exception as exc:
            raise IdentityRejected(f"token endpoint unreachable ({type(exc).__name__})") from exc
        if response.status_code != 200:
            raise IdentityRejected(f"token exchange refused (HTTP {response.status_code})")
        id_token = (response.json() or {}).get("id_token")
        if not id_token:
            raise IdentityRejected("the IdP returned no ID token")
        claims = self.verify_id_token(id_token, pending["nonce"])
        return self.identity_from(claims), safe_next(pending.get("next"))

    def verify_id_token(self, token: str, nonce: str) -> dict:
        import jwt

        try:
            key = self._jwks_client().get_signing_key_from_jwt(token).key
            claims = jwt.decode(
                token,
                key,
                algorithms=["RS256", "RS384", "RS512", "ES256", "ES384", "PS256"],
                audience=self.settings.client_id,
                issuer=self.settings.issuer,
                options={"require": ["exp", "iat", "sub", "iss", "aud"]},
                leeway=30,
            )
        except jwt.PyJWTError as exc:
            raise IdentityRejected(f"ID token rejected ({type(exc).__name__})") from exc
        if not hmac.compare_digest(str(claims.get("nonce", "")), nonce):
            raise IdentityRejected("ID token nonce does not match")
        return claims

    def identity_from(self, claims: Mapping[str, Any]) -> VerifiedIdentity:
        groups = claims.get(self.settings.groups_claim) or ()
        if isinstance(groups, str):
            groups = [groups]
        # Keycloak's group mapper may send full paths ("/lh-ap-admins"); Entra sends object IDs
        names = tuple(str(g).lstrip("/") for g in groups)
        return VerifiedIdentity(
            str(claims["iss"]),
            str(claims["sub"])[:320],
            self.key,
            claims.get("email"),
            claims.get("name") or claims.get("preferred_username") or claims.get("email"),
            names,
            email_verified=_verified(claims),
        )
