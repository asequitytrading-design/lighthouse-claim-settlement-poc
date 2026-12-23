"""Identity providers: who is signing in, as verified claims (ADR-028; Identity port 12).

A provider turns a request (or a persona choice) into a :class:`VerifiedIdentity` (issuer, subject,
e-mail, name, groups). The sign-in service does the rest (principal, group roles, session), so moving
from the dev personas to Keycloak, Entra ID or Okta changes only the profile's ``platform.identity``.

  dev              local profiles only: a persona from config/access/dev_personas.yaml
  databricks_apps  the Databricks Apps front door forwards the signed-in workspace user (headers)
  oidc_header      an authenticating proxy (AWS ALB OIDC, oauth2-proxy): the ALB's signed JWT
                   ``x-amzn-oidc-data`` is verified; plain headers only with trust_unsigned_headers
  oidc             the app's own Authorization Code + PKCE flow (item AC4, ``access.oidc``)
"""

from __future__ import annotations

import os
from abc import ABC
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Callable, Mapping

import yaml

from ..config import PROJECT_ROOT
from ..exceptions import ConfigurationError
from .errors import AccessError

PERSONAS_FILE = PROJECT_ROOT / "config" / "access" / "dev_personas.yaml"


class IdentityRejected(AccessError):
    """The identity the host presented could not be verified (bad signature, wrong issuer, expired)."""


@dataclass(frozen=True)
class VerifiedIdentity:
    issuer: str
    subject: str
    provider: str
    email: str | None = None
    display_name: str | None = None
    groups: tuple[str, ...] = ()
    email_verified: bool = False  # the provider vouches for the address: only then it links an invited person (UM-D2)


class IdentityProvider(ABC):  # noqa: B024  (every method has a default: providers override what they offer)
    key: str = "abstract"
    interactive: bool = False  # True: the person starts sign-in (persona picker, SSO redirect)

    def from_headers(self, headers: Mapping[str, str]) -> VerifiedIdentity | None:
        """Header providers: the identity the host put on this request (None: none present)."""
        return None


@dataclass(frozen=True)
class Persona:
    key: str
    name: str
    email: str
    groups: tuple[str, ...]
    title: str | None = None  # what the person is, when ``name`` was replaced by a local display name
    hidden: bool = False  # not offered on the sign-in page; tests and scripts still sign in with the key


@dataclass(frozen=True)
class DevDirectory:
    """The dev personas and the orgs and group mappings they rely on."""

    issuer: str
    personas: tuple[Persona, ...]
    organizations: tuple[tuple[str, str], ...]  # (org_id, name)
    group_mappings: tuple[tuple[str, str | None, str], ...]  # (group, org_id | None, role)

    @classmethod
    def load(cls, path: Path | str | None = None) -> "DevDirectory":
        source = Path(path) if path else PERSONAS_FILE
        try:
            data = yaml.safe_load(source.read_text(encoding="utf-8")) or {}
        except FileNotFoundError as exc:
            raise ConfigurationError(f"dev personas file not found: {source}") from exc
        personas = tuple(
            Persona(
                str(p["key"]),
                str(p["name"]),
                str(p["email"]),
                tuple(str(g) for g in p.get("groups") or ()),
                hidden=bool(p.get("hidden")),
            )
            for p in data.get("personas") or ()
        )
        if not personas:
            raise ConfigurationError(f"{source.name}: no personas")
        return cls(
            str(data.get("issuer") or "urn:lighthouse:dev"),
            personas,
            tuple((str(o["org_id"]), str(o["name"])) for o in data.get("organizations") or ()),
            tuple(
                (str(m["group"]), (str(m["org"]) if m.get("org") else None), str(m["role"]))
                for m in data.get("group_mappings") or ()
            ),
        )

    def with_names(self, path: Path | str) -> "DevDirectory":
        """The same personas under the display names of a local file (persona key: name). The repository keeps
        neutral names; people's names stay on the computer (``LIGHTHOUSE_DEV_NAMES``, git-ignored)."""
        source = Path(path) if Path(path).is_absolute() else PROJECT_ROOT / path
        try:
            names = yaml.safe_load(source.read_text(encoding="utf-8")) or {}
        except FileNotFoundError as exc:
            raise ConfigurationError(f"LIGHTHOUSE_DEV_NAMES: file not found: {source}") from exc
        if not isinstance(names, dict) or (unknown := sorted(set(map(str, names)) - {p.key for p in self.personas})):
            raise ConfigurationError(
                f"{source.name}: expected '<persona key>: <name>' lines with keys of dev_personas.yaml"
                + (f"; unknown: {', '.join(unknown)}" if isinstance(names, dict) else "")
            )
        return replace(
            self,
            personas=tuple(
                replace(p, name=str(names[p.key]).strip(), title=p.name) if names.get(p.key) else p
                for p in self.personas
            ),
        )

    def persona(self, key: str) -> Persona | None:
        return next((p for p in self.personas if p.key == key), None)


class DevPersonaProvider(IdentityProvider):
    key = "dev"
    interactive = True

    def __init__(self, directory: DevDirectory):
        self.directory = directory

    def identify(self, persona_key: str) -> VerifiedIdentity:
        persona = self.directory.persona(persona_key)
        if persona is None:
            raise IdentityRejected(f"unknown dev persona {persona_key!r}")
        return VerifiedIdentity(
            self.directory.issuer,
            f"dev:{persona.key}",
            self.key,
            persona.email,
            persona.name,
            persona.groups,
            email_verified=True,
        )


class DatabricksAppsProvider(IdentityProvider):
    """Databricks Apps authenticates the user (workspace SSO) and forwards them in headers. Groups are
    not forwarded: roles come from bindings granted in the app (SCIM lookup is a later item)."""

    key = "databricks_apps"

    def __init__(self, workspace: str | None = None):
        self.issuer = f"databricks:{(workspace or 'workspace').rstrip('/')}"

    def from_headers(self, headers: Mapping[str, str]) -> VerifiedIdentity | None:
        email = (headers.get("x-forwarded-email") or "").strip() or None
        user = (headers.get("x-forwarded-user") or "").strip() or None
        name = (headers.get("x-forwarded-preferred-username") or "").strip() or None
        subject = user or email
        if not subject:
            return None
        # the Databricks Apps front door signs the person in with workspace SSO and sets these headers itself
        return VerifiedIdentity(
            self.issuer, subject[:320], self.key, email, name or email, (), email_verified=bool(email)
        )


class OidcHeaderProvider(IdentityProvider):
    """AWS ALB OIDC (or oauth2-proxy) in front of ECS/EKS. The ALB signs the user claims (ES256) in
    ``x-amzn-oidc-data``; the key is fetched by ``kid`` from the regional endpoint and the signer ARN
    and expiry are checked. Every load balancer of a region signs with keys from that endpoint, so only a token
    naming ``expected_signer`` is accepted, and none when it is not set (X-74). ``trust_unsigned`` accepts
    oauth2-proxy's plain headers instead; only for a proxy the app cannot be reached around."""

    key = "oidc_header"
    ALB_KEYS = "https://public-keys.auth.elb.{region}.amazonaws.com/{kid}"

    def __init__(
        self,
        groups_claim: str = "groups",
        region: str | None = None,
        trust_unsigned: bool = False,
        expected_signer: str | None = None,
        key_fetcher: Callable[[str], str] | None = None,
    ):
        self.groups_claim, self.region, self.trust_unsigned = groups_claim, region, trust_unsigned
        self.expected_signer = expected_signer
        self._fetch = key_fetcher or self._fetch_alb_key
        self._keys: dict[str, str] = {}

    def _fetch_alb_key(self, kid: str) -> str:
        if not self.region:
            raise ConfigurationError("access.alb_region is required to verify ALB OIDC headers")
        import httpx

        response = httpx.get(self.ALB_KEYS.format(region=self.region, kid=kid), timeout=5.0)
        response.raise_for_status()
        return response.text

    def from_headers(self, headers: Mapping[str, str]) -> VerifiedIdentity | None:
        token = (headers.get("x-amzn-oidc-data") or "").strip()
        if token:
            return self._from_alb(token)
        if not self.trust_unsigned:
            return None
        email = (headers.get("x-auth-request-email") or headers.get("x-forwarded-email") or "").strip() or None
        subject = (headers.get("x-auth-request-user") or headers.get("x-forwarded-user") or email or "").strip()
        if not subject:
            return None
        groups = tuple(g.strip() for g in (headers.get("x-auth-request-groups") or "").split(",") if g.strip())
        return VerifiedIdentity(
            "proxy:oauth2-proxy",
            subject[:320],
            self.key,
            email,
            (headers.get("x-auth-request-preferred-username") or email),
            groups,
        )

    def _from_alb(self, token: str) -> VerifiedIdentity:
        import jwt

        try:
            header = jwt.get_unverified_header(token)
            kid = str(header.get("kid") or "")
            if header.get("alg") != "ES256" or not kid:
                raise IdentityRejected("ALB token must be ES256 with a key id")
            if not self.expected_signer:
                raise IdentityRejected("ALB token refused: no trusted load balancer is configured (access.alb_arn)")
            if header.get("signer") != self.expected_signer:
                raise IdentityRejected("ALB token from an unexpected load balancer")
            key = self._keys.get(kid) or self._keys.setdefault(kid, self._fetch(kid))
            options: dict[str, Any] = {"require": ["exp", "sub"], "verify_aud": False}
            claims = jwt.decode(token, key, algorithms=["ES256"], options=options)
        except IdentityRejected:
            raise
        except jwt.PyJWTError as exc:
            raise IdentityRejected(f"ALB token rejected ({type(exc).__name__})") from exc
        issuer = str(claims.get("iss") or header.get("iss") or "alb")
        groups = claims.get(self.groups_claim) or ()
        if isinstance(groups, str):
            groups = [g for g in groups.replace(",", " ").split() if g]
        return VerifiedIdentity(
            issuer,
            str(claims["sub"])[:320],
            self.key,
            claims.get("email"),
            claims.get("name") or claims.get("preferred_username") or claims.get("email"),
            tuple(str(g) for g in groups),
            email_verified=bool(claims.get("email")) and str(claims.get("email_verified", "true")).lower() != "false",
        )


def _verified(claims: Mapping[str, Any]) -> bool:
    """The OIDC claim ``email_verified`` (a boolean, or "true" from some providers)."""
    return str(claims.get("email_verified", "")).lower() == "true" and bool(claims.get("email"))


def provider_for(profile, workspace: str | None = None) -> IdentityProvider | None:
    """The provider named by ``platform.identity`` (None: ``none``, no sign-in)."""
    platform = getattr(profile, "platform", None)
    access = getattr(profile, "access", None)
    key = (
        (getattr(platform, "identity", None) if platform is not None else getattr(access, "identity", None)) or "none"
    ).lower()
    if key == "dev":
        if getattr(profile, "environment", "") not in ("local", "test") and not str(profile.name).startswith("local"):
            raise ConfigurationError("platform.identity dev is for local profiles only")
        directory = DevDirectory.load(getattr(access, "personas_file", None))
        names = os.environ.get("LIGHTHOUSE_DEV_NAMES", "").strip()
        return DevPersonaProvider(directory.with_names(names) if names else directory)
    if key == "databricks_apps":
        return DatabricksAppsProvider(workspace)
    if key == "oidc_header":
        alb_arn = getattr(access, "alb_arn", None)
        trust_unsigned = bool(getattr(access, "trust_unsigned_headers", False))
        # with access off nobody signs in from a header, so a profile may name this provider without the setting
        if not alb_arn and not trust_unsigned and getattr(access, "mode", "off") != "off":
            raise ConfigurationError(
                "platform.identity oidc_header needs access.alb_arn, the ARN of the load balancer whose tokens are "
                "trusted (or access.trust_unsigned_headers for a proxy the app cannot be reached around)"
            )
        return OidcHeaderProvider(
            getattr(access, "groups_claim", "groups"), getattr(access, "alb_region", None), trust_unsigned, alb_arn
        )
    if key == "oidc":
        from .oidc import OidcProvider  # item AC4

        return OidcProvider.from_config(access)
    return None
