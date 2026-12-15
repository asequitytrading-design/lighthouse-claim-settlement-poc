"""Who is calling the app (Identity port, R13 step 5; docs/portability.md port 12).

The app records who pressed a button (``recorded_by`` next to the reviewer the form names, the
author of a dataset change). Where that identity comes from depends on the host, so it is one
resolver chosen by ``platform.identity`` in the profile:

  databricks_apps   Databricks Apps forwards the signed-in user (X-Forwarded-Email /
                    X-Forwarded-Preferred-Username)
  oidc_header       an authenticating proxy in front of the app (AWS ALB OIDC, oauth2-proxy, an API
                    gateway) puts the verified user in a header: ``platform.identity_header`` or
                    the common defaults
  none              no identity (local runs): callers fall back to the login name

Only a host that authenticates the user may set these headers; the app trusts them because it is
not reachable around that host (Databricks Apps, a private load balancer). On-behalf-of-user
credentials (acting *as* the user against Unity Catalog, roadmap R4) build on this resolver.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Callable, Mapping

from ..exceptions import ConfigurationError


class IdentityResolver(ABC):
    key: str = "abstract"

    @abstractmethod
    def user(self, headers: Mapping[str, str]) -> str | None:
        """The signed-in user's identifier, or None when the host forwards none."""

    def as_callable(self, headers: Mapping[str, str]) -> Callable[[], str] | None:
        """The shape the registry and dataset services take (None: use the login name)."""
        found = self.user(headers)
        return (lambda: found) if found else None


class _HeaderIdentity(IdentityResolver):
    headers: tuple[str, ...] = ()

    def user(self, headers: Mapping[str, str]) -> str | None:
        for name in self.headers:
            value = (headers.get(name) or "").strip()
            if value:
                return value[:320]
        return None


class DatabricksAppsIdentity(_HeaderIdentity):
    key = "databricks_apps"
    headers = ("x-forwarded-email", "x-forwarded-preferred-username")


class OidcHeaderIdentity(_HeaderIdentity):
    key = "oidc_header"
    DEFAULT = ("x-amzn-oidc-identity", "x-forwarded-email", "x-auth-request-email", "x-forwarded-user")

    def __init__(self, header: str | None = None):
        self.headers = (header.lower(),) if header else self.DEFAULT


class NoIdentity(IdentityResolver):
    key = "none"

    def user(self, headers: Mapping[str, str]) -> str | None:
        return None


def identity_named(key: str | None, header: str | None = None) -> IdentityResolver:
    name = (key or DatabricksAppsIdentity.key).lower()
    if name == DatabricksAppsIdentity.key:
        return DatabricksAppsIdentity()
    if name == OidcHeaderIdentity.key:
        return OidcHeaderIdentity(header)
    if name in (NoIdentity.key, "dev", "oidc"):      # session sign-in (ADR-028): no per-request header
        return NoIdentity()
    raise ConfigurationError(f"platform.identity must be one of "
                             f"{[DatabricksAppsIdentity.key, OidcHeaderIdentity.key, NoIdentity.key, "dev", "oidc"]} (got {key!r})")


def identity_for(profile) -> IdentityResolver:
    platform = getattr(profile, "platform", None)
    return identity_named(getattr(platform, "identity", None), getattr(platform, "identity_header", None))
