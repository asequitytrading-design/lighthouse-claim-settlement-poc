"""Does this Kong connection work? (ADR-042). Run before a connection is saved, and from the page's Test button.

No model is called: an empty request is refused by Kong itself, after it has checked the route and the key. What the
servers answer is judged here and never passed on, and no redirect is followed.
"""

from __future__ import annotations

import ipaddress
import logging
import secrets
import socket
import time
from dataclasses import dataclass
from typing import Any, Callable, Iterable
from urllib.parse import urlsplit

from ..config import GatewayConfig
from ..exceptions import ConfigurationError, GatewayAdminError
from .gateway_admin import KongGatewayAdmin

OK, WARNING, FAILED, SKIPPED = "ok", "warning", "failed", "skipped"
LOG_PLUGINS = {
    "file-log",
    "http-log",
    "tcp-log",
    "udp-log",
    "syslog",
    "kafka-log",
    "loggly",
    "datadog",
    "opentelemetry",
}


@dataclass(frozen=True)
class Check:
    name: str
    status: str
    detail: str


@dataclass(frozen=True)
class Route:
    route: str
    path: str = "chat/completions"


class GatewayProbe:
    """``client`` makes an ``httpx.Client`` for an address and its headers (injected in tests)."""

    def __init__(
        self,
        config: GatewayConfig,
        routes: Iterable[Route],
        logger: logging.Logger,
        known_agents: set[str] | None = None,
        new_target: bool = False,
        client: Callable[..., Any] | None = None,
        admin: KongGatewayAdmin | None = None,
        patience: float = 10.0,
    ):
        self.config, self.routes, self._logger = config, list(routes), logger
        self._known, self._new_target, self._client, self._admin = known_agents, new_target, client, admin
        self._patience, self.checks, self._found = patience, [], None

    def run(self) -> list[Check]:
        reached = self._address_allowed("Address for model calls", self.config.base_url) and self._proxy()
        if self.config.admin.kind == "none":
            self._add("Admin API", SKIPPED, "Nebula does not manage agents and keys in this Kong.")
        elif self._address_allowed("Admin API", self.config.admin.url):
            self._manage(reached)
        return self.checks

    @property
    def passed(self) -> bool:
        return all(c.status != FAILED for c in self.checks)

    def _add(self, name: str, status: str, detail: str) -> bool:
        self.checks.append(Check(name, status, detail))
        return status != FAILED

    # -------------------------------------------------------------- addresses
    def _address_allowed(self, name: str, url: str | None) -> bool:
        """Cloud metadata services answer on link-local addresses: never a gateway, and never asked."""
        parts = urlsplit(url or "")
        try:
            found = {
                ipaddress.ip_address(a[4][0].split("%")[0])
                for a in socket.getaddrinfo(parts.hostname, parts.port or 443, type=socket.SOCK_STREAM)
            }
        except (OSError, ValueError, UnicodeError):
            return self._add(
                name, FAILED, f"The name {parts.hostname} is not known from here. Check the address and the network."
            )
        for ip in found:
            ip = getattr(ip, "ipv4_mapped", None) or ip
            if ip.is_link_local or ip.is_multicast or ip.is_unspecified or str(ip) == "fd00:ec2::254":
                return self._add(name, FAILED, "This address cannot be a gateway.")
        return True

    # -------------------------------------------------------------- model calls
    def _send(self, http: Any, route: Route, headers: dict) -> tuple[int, bool, bool]:
        """(status, the answer is from Kong, no route matched)"""
        answer = http.post(f"{self.config.base_url}/{route.route}/{route.path}", json={}, headers=headers)
        seen = " ".join(answer.headers.get(h, "") for h in ("server", "via")).lower()
        missing = answer.status_code == 404 and "no route matched" in answer.text[:500].lower()
        kong = "kong" in seen or missing or any(h.lower().startswith("x-kong-") for h in answer.headers)
        return answer.status_code, kong, missing

    def _http(self):
        if self._client is not None:
            return self._client()
        import httpx

        return httpx.Client(timeout=10.0, follow_redirects=False)

    def _proxy(self) -> bool:
        import httpx

        from ..gateway import build_auth

        name = "Address for model calls"
        try:
            key = build_auth(self.config.auth).headers()
        except ConfigurationError:
            return self._add(
                "Platform key", FAILED, "There is no key that can be used. Enter the key Kong has for the platform."
            )
        if not self.routes:
            return self._add(
                name, WARNING, "No model has a gateway route yet, so nothing was called. Add one in Model Management."
            )
        missing, wrong, refused, open_, found = [], [], False, [], []
        try:
            with self._http() as http:
                for route in self.routes:
                    status, kong, unmatched = self._send(http, route, key)
                    if 300 <= status < 400:
                        return self._add(
                            name, FAILED, "The address answers with a redirect. Enter the address it leads to."
                        )
                    if not kong:
                        return self._add(
                            name,
                            FAILED,
                            f"Something answers there (status {status}), but it does not look like Kong. "
                            "Check the host, the port and the path.",
                        )
                    if unmatched:
                        missing.append(route.route)
                    elif status in (401, 403):
                        refused = True
                        break
                    elif status in (400, 415, 422):
                        found.append(route)
                        if self._send(http, route, {})[0] not in (401, 403):
                            open_.append(route.route)
                    else:
                        wrong.append(f"{route.route} ({status})")
        except httpx.HTTPError as exc:
            self._logger.info("gateway_probe_no_answer", extra={"error_type": type(exc).__name__})
            return self._add(
                name,
                FAILED,
                "Kong does not answer at this address. Check the host, the port, the certificate "
                "and whether the network lets Nebula reach it.",
            )
        self._add(name, OK, "Kong answers.")
        if refused:
            return self._add("Platform key", FAILED, "Kong does not accept the key. Check the key and the header name.")
        if found:
            self._found = found[0]
            self._add("Platform key", OK, "Kong accepts the key.")
        else:
            self._add(
                "Platform key", WARNING, "The key could not be checked, because no model route answered as expected."
            )
        if missing or wrong:
            parts = [f"not in Kong: {', '.join(missing)}"] * bool(missing) + [
                f"unexpected answer: {', '.join(wrong)}"
            ] * bool(wrong)
            self._add(
                "Model routes",
                WARNING,
                f"{len(found)} of {len(self.routes)} work; {'; '.join(parts)}. Ask the Kong team to "
                "add them, or correct the route in Model Management.",
            )
        else:
            self._add("Model routes", OK, f"All {len(found)} work: {', '.join(r.route for r in found)}.")
        if open_:
            self._add(
                "Calls without a key",
                WARNING,
                f"Kong answers {', '.join(open_)} without a key. Ask the Kong team to add "
                "key-auth, else agents cannot be told apart or stopped.",
            )
        return True

    # -------------------------------------------------------------- Admin API
    def _manage(self, reached: bool) -> None:
        admin = self._admin or KongGatewayAdmin(self.config.admin, self._logger)
        name = "Admin API"
        try:
            about = admin.about()
        except GatewayAdminError as exc:
            self._add(
                name,
                FAILED,
                {
                    "unreachable": "The Admin API does not answer. Check the address and whether the network lets Nebula reach it.",
                    "not_allowed": "The Admin API does not accept the token. Enter a valid one.",
                }.get(
                    exc.code,
                    "Something answers there, but it is not Kong's Admin API. It usually has a port of its own.",
                ),
            )
            return
        if not about.get("version"):
            self._add(
                name,
                FAILED,
                "Something answers there, but it is not Kong's Admin API. It usually has a port of its own.",
            )
            return
        edition = "open source" if about.get("edition", "community") == "community" else about["edition"]
        self._add(name, OK, f"Kong {about['version']}, {edition}.")
        if about.get("database") == "off":
            self._add(
                "Changes in Kong",
                FAILED,
                "This Kong has no database, so nothing can be changed through its Admin API. Ask the "
                "Kong team for one with a database, or let them manage the agents' keys.",
            )
            return
        try:
            present = set(admin.agents())
        except GatewayAdminError as exc:
            workspace = self.config.admin.workspace
            self._add(
                "Changes in Kong",
                FAILED,
                "The token may not read consumers."
                if exc.code == "not_allowed"
                else f"There is no workspace {workspace}."
                if workspace
                else "Kong's consumers cannot be read.",
            )
            return
        strangers = present - (self._known or set())
        if self._new_target and strangers:
            self._add(
                "Environment name",
                FAILED,
                f"Another Nebula already uses the name {self.config.admin.environment} in this Kong "
                f"({len(strangers)} agents). Choose another name, else its agents would be removed.",
            )
            return
        self._write(admin, reached)
        self._details(admin)

    def _write(self, admin: KongGatewayAdmin, reached: bool) -> None:
        """Create a consumer with a key, use the key once, remove both: what saving an agent needs, proven."""
        import httpx

        consumer, key = f"nebula-check:{secrets.token_hex(8)}", "neb_" + secrets.token_urlsafe(32)
        accepted, code = None, None
        try:
            admin.create_check(consumer, key)
            if reached and self._found is not None and self.config.auth.header:
                accepted, until = False, time.monotonic() + self._patience
                with self._http() as http:
                    while not accepted and time.monotonic() < until:
                        accepted = self._send(http, self._found, {self.config.auth.header: key})[0] not in (401, 403)
                        if not accepted:
                            time.sleep(min(0.5, self._patience))
        except GatewayAdminError as exc:
            code = exc.code
        except httpx.HTTPError:
            accepted = False
        finally:
            try:
                admin.remove_check(consumer)
            except GatewayAdminError as exc:
                self._logger.warning("gateway_check_consumer_left", extra={"reason": exc.code})
                code = code or "left"
        if code:
            self._add(
                "Changes in Kong",
                FAILED,
                "The token may not create and remove consumers and their keys."
                if code in ("not_allowed", "left")
                else "Kong did not accept a test consumer. Its key-auth plugin may be switched off.",
            )
            return
        self._add("Changes in Kong", OK, "Nebula can create and remove consumers and keys.")
        if accepted is False:
            self._add(
                "New keys",
                WARNING,
                "A new key did not work at the address for model calls within 10 seconds. Check that both "
                "addresses belong to the same Kong.",
            )
        elif accepted:
            self._add("New keys", OK, "A new key works at the address for model calls.")

    def _details(self, admin: KongGatewayAdmin) -> None:
        try:
            fixed = [r.route for r in self.routes if admin.model_of(r.route) is None]
            logs = admin.global_plugins() & LOG_PLUGINS
        except GatewayAdminError:
            self._add(
                "Plugins",
                WARNING,
                "The token may not read routes and plugins, so models behind an alias cannot be changed here.",
            )
            return
        if fixed:
            self._add(
                "Model behind an alias",
                WARNING,
                f"Cannot be changed here for {', '.join(fixed)}: there is no route of that name "
                "with the ai-proxy plugin.",
            )
        if not logs:
            self._add(
                "Call log",
                WARNING,
                "Kong has no log plugin for all routes, so calls and cost per agent cannot be counted.",
            )


def routes_of(profile: Any) -> list[Route]:
    found = {}
    for model in profile.models.values():
        if model.kind == "gateway" and model.route:
            found.setdefault(
                model.route, Route(model.route, "embeddings" if model.task == "embeddings" else "chat/completions")
            )
    return list(found.values())


def as_rows(checks: list[Check]) -> list[dict]:
    return [{"name": c.name, "status": c.status, "detail": c.detail} for c in checks]
