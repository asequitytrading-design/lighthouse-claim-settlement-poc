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
from typing import Any, Mapping
from urllib.parse import quote

from ..config import GatewayAdminConfig
from ..exceptions import (ConfigurationError, GatewayAdminError, GatewayAdminNotAllowed, GatewayAdminOff,
                          GatewayAdminUnreachable)

MANAGED_TAG = "managed-by:nebula"
PAGE_SIZE = 500
_UNSAFE_TAG = re.compile(r"[,/\s]+")             # Kong tags hold no comma and no slash


@dataclass(frozen=True)
class GatewayIdentity:
    """What the gateway should know about one agent."""
    agent_id: str
    org_id: str


@dataclass(frozen=True)
class GatewayKey:
    """A key in the gateway, without its value."""
    ref: str
    created_at: float | None                     # seconds since 1970


@dataclass(frozen=True)
class GatewayAgentState:
    """One agent as the gateway has it. ``matches`` compares it with the registry."""
    agent_id: str
    tags: frozenset[str]
    custom_id: str | None
    keys: tuple[GatewayKey, ...] = ()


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


class NoGatewayAdmin(GatewayAdmin):
    """The gateway is managed by its own team."""

    kind, enabled = "none", False

    def _off(self, *_: Any):
        raise GatewayAdminOff("gateway.admin.kind is none")

    agents = matches = put_agent = remove_agent = add_key = keys = remove_key = _off


class KongGatewayAdmin(GatewayAdmin):
    """Kong's Admin API. ``client`` is an ``httpx.Client`` (injected in tests)."""

    kind, label = "kong", "Kong"

    def __init__(self, config: GatewayAdminConfig, logger: logging.Logger, client: Any = None,
                 env: Mapping[str, str] | None = None):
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
            if self._config.token_env:
                token = self._env.get(self._config.token_env)
                if not token:
                    raise ConfigurationError(f"Environment variable {self._config.token_env} is not set")
                headers["Kong-Admin-Token"] = token
            self._client = httpx.Client(base_url=self._config.url, headers=headers, timeout=10.0)
        return self._client

    def _call(self, method: str, path: str, body: dict | None = None, params: dict | None = None,
              missing_ok: bool = False) -> dict:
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
        """Every object with our two tags (a comma between tags means both), page by page."""
        rows, params = [], {"tags": f"{MANAGED_TAG},{self._env_tag}", "size": PAGE_SIZE}
        while True:
            page = self._call("GET", self._path(*parts), params=params)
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
        found = {}
        for row in self._all("consumers"):
            name = row.get("username") or ""
            if name.startswith(prefix):
                agent_id = name[len(prefix):]
                found[agent_id] = GatewayAgentState(agent_id, frozenset(row.get("tags") or ()), row.get("custom_id"),
                                                    _newest_first(keys.get(row["id"], [])))
        return found

    def matches(self, state: GatewayAgentState, wanted: GatewayIdentity) -> bool:
        return state.tags == frozenset(self._tags(wanted)) and state.custom_id == self.username(wanted.agent_id)

    def put_agent(self, wanted: GatewayIdentity) -> None:
        name = self.username(wanted.agent_id)
        self._call("PUT", self._path("consumers", name), {"custom_id": name, "tags": self._tags(wanted)})

    def remove_agent(self, agent_id: str) -> None:
        self._call("DELETE", self._path("consumers", self.username(agent_id)), missing_ok=True)

    def add_key(self, agent_id: str, key: str) -> GatewayKey:
        return _key(self._call("POST", self._path("consumers", self.username(agent_id), "key-auth"),
                               {"key": key, "tags": [MANAGED_TAG, self._env_tag]}))

    def keys(self, agent_id: str) -> tuple[GatewayKey, ...]:
        rows, params = [], {"size": PAGE_SIZE}
        while True:
            page = self._call("GET", self._path("consumers", self.username(agent_id), "key-auth"), params=params,
                              missing_ok=True)
            rows += page.get("data") or []
            if not page.get("offset"):
                return _newest_first([_key(r) for r in rows])
            params = {**params, "offset": page["offset"]}

    def remove_key(self, agent_id: str, ref: str) -> None:
        self._call("DELETE", self._path("consumers", self.username(agent_id), "key-auth", ref), missing_ok=True)


def _key(row: dict) -> GatewayKey:
    """A credential without its value: the rest of the answer is dropped here."""
    if not row.get("id"):
        raise GatewayAdminError("Kong Admin API answered without the key's ID")
    return GatewayKey(str(row["id"]), float(row["created_at"]) if row.get("created_at") is not None else None)


def _newest_first(keys: list[GatewayKey]) -> tuple[GatewayKey, ...]:
    return tuple(sorted(keys, key=lambda k: (-(k.created_at or 0), k.ref)))


def gateway_admin_for(profile, logger: logging.Logger) -> GatewayAdmin:
    """The profile's implementation (``gateway.admin.kind``)."""
    admin = getattr(getattr(profile, "gateway", None), "admin", None)
    if admin is None or admin.kind == "none":
        return NoGatewayAdmin()
    return KongGatewayAdmin(admin, logger)
