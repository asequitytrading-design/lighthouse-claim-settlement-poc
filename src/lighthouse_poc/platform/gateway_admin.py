"""GatewayAdmin port (ADR-039, docs/portability.md): Nebula changes the AI gateway's settings.

Nebula sets the rules and the gateway applies them by itself: no model call passes through here. An
implementation knows one gateway's admin interface and nothing of the Agent Registry:

  kong   Kong's Admin API (open source and paid): an agent is a consumer, its key a key-auth credential
  none   this environment does not manage its gateway

Every object carries two tags, ``managed-by:nebula`` and ``nebula-env:<environment>``. Only objects with both are
listed, changed or removed, so other consumers and other Nebula environments on the same gateway stay untouched.
Keys pass through this module once, when they are created; they are never logged and never read back.
"""

from __future__ import annotations

import logging
import os
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, Callable, Mapping
from urllib.parse import quote

from ..config import GatewayAdminConfig
from ..exceptions import (
    ConfigurationError,
    GatewayAdminError,
    GatewayAdminNotAllowed,
    GatewayAdminOff,
    GatewayAdminUnreachable,
)

MANAGED_TAG = "managed-by:nebula"
BLOCKED = "nebula-blocked:"  # Kong group: its members may not call the route named after it
PAGE_SIZE = 500
_UNSAFE_TAG = re.compile(r"[,/\s]+")  # Kong tags hold no comma and no slash


@dataclass(frozen=True)
class GatewayIdentity:
    """What the gateway should know about one agent."""

    agent_id: str
    org_id: str
    blocked: tuple[str, ...] = ()  # routes (aliases) the agent must not call


@dataclass(frozen=True)
class GatewayKey:
    """A key in the gateway, without its value."""

    ref: str
    created_at: float | None  # seconds since 1970


@dataclass(frozen=True)
class GatewayAgentState:
    """One agent as the gateway has it. ``matches`` compares it with the registry."""

    agent_id: str
    tags: frozenset[str]
    custom_id: str | None
    keys: tuple[GatewayKey, ...] = ()
    blocked: frozenset[str] = frozenset()


class GatewayAdmin(ABC):
    """Port: agents and their keys in the gateway. Failures are :class:`GatewayAdminError`."""

    kind = "abstract"
    label = "AI gateway"
    enabled = True

    @abstractmethod
    def agents(self) -> dict[str, GatewayAgentState]:
        """Every agent this environment created in the gateway."""

    @abstractmethod
    def matches(self, state: GatewayAgentState, wanted: GatewayIdentity) -> bool:
        """The gateway's entry is as the registry wants it."""

    @abstractmethod
    def put_agent(self, wanted: GatewayIdentity) -> None:
        """Create or correct the agent; its keys stay."""

    @abstractmethod
    def remove_agent(self, agent_id: str) -> None:
        """Remove the agent with its keys (nothing to do when it is not there)."""

    @abstractmethod
    def add_key(self, agent_id: str, key: str) -> GatewayKey:
        """Give the agent one more key."""

    @abstractmethod
    def keys(self, agent_id: str) -> tuple[GatewayKey, ...]:
        """The agent's keys, without their values."""

    @abstractmethod
    def remove_key(self, agent_id: str, ref: str) -> None:
        """Take one key away (nothing to do when it is not there)."""

    @abstractmethod
    def guard(self, route: str) -> bool:
        """Make the route refuse agents that are blocked from it. True when something had to change."""

    @abstractmethod
    def model_of(self, route: str) -> str | None:
        """The model behind a route; None when the route is missing or has no single model."""

    @abstractmethod
    def set_model(self, route: str, model: str) -> None:
        """Put another model behind the route; provider, address and credentials stay."""


class NoGatewayAdmin(GatewayAdmin):
    """The gateway is managed by its own team."""

    kind, enabled = "none", False

    def _off(self, *_: Any):
        raise GatewayAdminOff("gateway.admin.kind is none")

    agents = matches = put_agent = remove_agent = add_key = keys = remove_key = guard = model_of = set_model = _off


class KongGatewayAdmin(GatewayAdmin):
    """Kong's Admin API. ``client`` is an ``httpx.Client`` (injected in tests)."""

    kind, label = "kong", "Kong"

    def __init__(
        self,
        config: GatewayAdminConfig,
        logger: logging.Logger,
        client: Any = None,
        env: Mapping[str, str] | None = None,
    ):
        self._config, self._logger, self._client = config, logger, client
        self._env = os.environ if env is None else env
        self.environment = config.environment
        self._env_tag = f"nebula-env:{config.environment}"

    # -------------------------------------------------------------- names
    def username(self, agent_id: str) -> str:
        return f"nebula:{self.environment}:{agent_id}"

    def _tags(self, wanted: GatewayIdentity) -> list[str]:
        return [MANAGED_TAG, self._env_tag, f"agent:{wanted.agent_id}", f"org:{_UNSAFE_TAG.sub('-', wanted.org_id)}"]

    def _path(self, *parts: str) -> str:
        base = [self._config.workspace] if self._config.workspace else []
        return "/" + "/".join(quote(p, safe="") for p in (*base, *parts))

    # -------------------------------------------------------------- calls
    def _http(self):
        if self._client is None:
            import httpx

            headers = {}
            if self._config.token_stored:
                if not self._config.token:
                    raise GatewayAdminNotAllowed("the stored Admin API token cannot be read")
                headers["Kong-Admin-Token"] = self._config.token
            elif self._config.token_env:
                token = self._env.get(self._config.token_env)
                if not token:
                    raise ConfigurationError(f"Environment variable {self._config.token_env} is not set")
                headers["Kong-Admin-Token"] = token
            self._client = httpx.Client(base_url=self._config.url, headers=headers, timeout=10.0)
        return self._client

    def _call(
        self, method: str, path: str, body: dict | None = None, params: dict | None = None, missing_ok: bool = False
    ) -> dict:
        """One Admin API call. Errors name the method and status only: a body can hold a key."""
        import httpx

        try:
            answer = self._http().request(method, path, json=body, params=params)
        except httpx.HTTPError as exc:
            raise GatewayAdminUnreachable(f"Kong Admin API did not answer ({type(exc).__name__})") from None
        status = answer.status_code
        if status == 404 and missing_ok:
            return {}
        if status in (401, 403):
            raise GatewayAdminNotAllowed(f"Kong Admin API refused {method} (status {status})")
        if status >= 500:
            raise GatewayAdminUnreachable(f"Kong Admin API failed on {method} (status {status})")
        if status >= 400:
            raise GatewayAdminError(f"Kong Admin API did not accept {method} (status {status})")
        if status == 204 or not answer.content:
            return {}
        try:
            parsed = answer.json()
        except ValueError:
            raise GatewayAdminError(f"Kong Admin API answered {method} with something else than JSON") from None
        if not isinstance(parsed, dict):
            raise GatewayAdminError(f"Kong Admin API answered {method} in an unknown format")
        return parsed

    def _all(self, *parts: str) -> list[dict]:
        """Every object with our two tags (a comma between tags means both)."""
        return self._pages(*parts, missing_ok=False, tags=f"{MANAGED_TAG},{self._env_tag}")

    def _pages(self, *parts: str, missing_ok: bool = True, **filters: str) -> list[dict]:
        """Every object of a list, page by page; none when what it belongs to is not there."""
        rows, params = [], {**filters, "size": PAGE_SIZE}
        while True:
            page = self._call("GET", self._path(*parts), params=params, missing_ok=missing_ok)
            rows += page.get("data") or []
            if not page.get("offset"):
                return rows
            params = {**params, "offset": page["offset"]}

    # -------------------------------------------------------------- port
    def agents(self) -> dict[str, GatewayAgentState]:
        prefix = self.username("")
        keys: dict[str, list[GatewayKey]] = {}
        for row in self._all("key-auths"):
            keys.setdefault((row.get("consumer") or {}).get("id"), []).append(_key(row))
        blocked: dict[str, set[str]] = {}
        for row in self._all("acls"):
            if str(row.get("group")).startswith(BLOCKED):
                blocked.setdefault((row.get("consumer") or {}).get("id"), set()).add(row["group"][len(BLOCKED) :])
        found = {}
        for row in self._all("consumers"):
            name = row.get("username") or ""
            if name.startswith(prefix):
                agent_id = name[len(prefix) :]
                found[agent_id] = GatewayAgentState(
                    agent_id,
                    frozenset(row.get("tags") or ()),
                    row.get("custom_id"),
                    _newest_first(keys.get(row["id"], [])),
                    frozenset(blocked.get(row["id"], ())),
                )
        return found

    def matches(self, state: GatewayAgentState, wanted: GatewayIdentity) -> bool:
        return (
            state.tags == frozenset(self._tags(wanted))
            and state.custom_id == self.username(wanted.agent_id)
            and state.blocked == frozenset(wanted.blocked)
        )

    def put_agent(self, wanted: GatewayIdentity) -> None:
        name = self.username(wanted.agent_id)
        self._call("PUT", self._path("consumers", name), {"custom_id": name, "tags": self._tags(wanted)})
        for route in wanted.blocked:
            self.guard(route)
        groups = self._pages("consumers", name, "acls")
        has = {str(g.get("group")) for g in groups}
        for route in wanted.blocked:  # block first, then allow: never more open than before or after
            if BLOCKED + route not in has:
                self._call(
                    "POST",
                    self._path("consumers", name, "acls"),
                    {"group": BLOCKED + route, "tags": [MANAGED_TAG, self._env_tag]},
                )
        for group in groups:
            label = str(group.get("group"))
            if label.startswith(BLOCKED) and label[len(BLOCKED) :] not in wanted.blocked:
                self._call("DELETE", self._path("consumers", name, "acls", str(group["id"])), missing_ok=True)

    def remove_agent(self, agent_id: str) -> None:
        self._call("DELETE", self._path("consumers", self.username(agent_id)), missing_ok=True)

    def add_key(self, agent_id: str, key: str) -> GatewayKey:
        return _key(
            self._call(
                "POST",
                self._path("consumers", self.username(agent_id), "key-auth"),
                {"key": key, "tags": [MANAGED_TAG, self._env_tag]},
            )
        )

    def keys(self, agent_id: str) -> tuple[GatewayKey, ...]:
        return _newest_first([_key(r) for r in self._pages("consumers", self.username(agent_id), "key-auth")])

    def remove_key(self, agent_id: str, ref: str) -> None:
        self._call("DELETE", self._path("consumers", self.username(agent_id), "key-auth", ref), missing_ok=True)

    # -------------------------------------------------------------- checks of a connection (platform/gateway_probe.py)
    def about(self) -> dict:
        """Version, edition and kind of database; nothing else of Kong's configuration."""
        answer = self._call("GET", "/")
        configuration = answer.get("configuration") if isinstance(answer.get("configuration"), dict) else {}
        return {
            "version": answer.get("version"),
            "edition": answer.get("edition") or "community",
            "database": configuration.get("database"),
        }

    def create_check(self, name: str, key: str) -> None:
        """A consumer with a key for a few seconds. Without the environment tag: no check takes it for an agent."""
        self._call("PUT", self._path("consumers", name), {"tags": [MANAGED_TAG]})
        self._call("POST", self._path("consumers", name, "key-auth"), {"key": key, "tags": [MANAGED_TAG]})

    def remove_check(self, name: str) -> None:
        self._call("DELETE", self._path("consumers", name), missing_ok=True)

    def global_plugins(self) -> set[str]:
        return {
            str(p.get("name"))
            for p in self._pages("plugins")
            if p.get("enabled", True) and not (p.get("route") or p.get("service") or p.get("consumer"))
        }

    # -------------------------------------------------------------- routes
    def _plugin(self, route: str, name: str) -> dict | None:
        return next((p for p in self._pages("routes", route, "plugins") if p.get("name") == name), None)

    def guard(self, route: str) -> bool:
        """Kong's ``acl`` plugin on the route, refusing our group only: other consumers are not affected. Several
        Nebula environments share it, so it carries no environment tag."""
        wanted = {"deny": [BLOCKED + route], "hide_groups_header": True}
        found = self._plugin(route, "acl")
        if found is None:
            return bool(
                self._call(
                    "POST",
                    self._path("routes", route, "plugins"),
                    {"name": "acl", "config": wanted, "tags": [MANAGED_TAG]},
                    missing_ok=True,
                )
            )
        config = found.get("config") or {}
        if config.get("deny") == wanted["deny"] and not config.get("allow") and found.get("enabled", True):
            return False
        if MANAGED_TAG not in (found.get("tags") or ()):  # Kong allows one per route, and this one is not ours
            raise GatewayAdminError(f"the route {route} already has an access list of its own")
        self._call(
            "PATCH",
            self._path("routes", route, "plugins", str(found["id"])),
            {"config": {**wanted, "allow": None}, "enabled": True},
        )
        return True

    def model_of(self, route: str) -> str | None:
        found = self._plugin(route, "ai-proxy")
        return (((found or {}).get("config") or {}).get("model") or {}).get("name")

    def set_model(self, route: str, model: str) -> None:
        found = self._plugin(route, "ai-proxy")
        if found is None:
            raise GatewayAdminError(f"the route {route} has no ai-proxy plugin")
        self._call(
            "PATCH", self._path("routes", route, "plugins", str(found["id"])), {"config": {"model": {"name": model}}}
        )


def _key(row: dict) -> GatewayKey:
    """A credential without its value: the rest of the answer is dropped here."""
    if not row.get("id"):
        raise GatewayAdminError("Kong Admin API answered without the key's ID")
    return GatewayKey(str(row["id"]), float(row["created_at"]) if row.get("created_at") is not None else None)


def _newest_first(keys: list[GatewayKey]) -> tuple[GatewayKey, ...]:
    return tuple(sorted(keys, key=lambda k: (-(k.created_at or 0), k.ref)))


class FollowingGatewayAdmin:
    """The admin of a connection that can change while the app runs (ADR-042): each call uses the settings in force."""

    def __init__(
        self,
        config: Callable[[], GatewayAdminConfig],
        logger: logging.Logger,
        make: Callable[[GatewayAdminConfig], GatewayAdmin] | None = None,
    ):
        self._config, self._made = config, (None, None)
        self._make = make or (lambda c: NoGatewayAdmin() if c.kind == "none" else KongGatewayAdmin(c, logger))

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError(name)
        config, (known, admin) = self._config(), self._made
        if admin is None or known != config:
            admin = self._make(config)
            self._made = (config, admin)
        return getattr(admin, name)


def gateway_admin_for(profile, logger: logging.Logger) -> GatewayAdmin:
    """The profile's implementation (``gateway.admin.kind``); it follows a connection saved in the app."""
    if getattr(profile, "connection", None) is not None:
        return FollowingGatewayAdmin(lambda: profile.gateway.admin, logger)
    admin = getattr(getattr(profile, "gateway", None), "admin", None)
    if admin is None or admin.kind == "none":
        return NoGatewayAdmin()
    return KongGatewayAdmin(admin, logger)
