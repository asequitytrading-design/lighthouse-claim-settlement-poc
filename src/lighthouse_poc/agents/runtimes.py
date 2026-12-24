"""What runs a registered agent (X-89), built the same way in the app and in a worker service (X-90).

A *runtime* is the code an Agent Registry entry names in its ``runtime`` column. It has the interface it opens in and,
for agents that answer in the chat, a factory that receives the agent's entry (its own prompt, model and tools) with
what every agent may use (:class:`AgentDeps`). :class:`AgentPool` builds agents through those factories and keeps them
until their entry, the settings saved in the app or the model routes change. A new agent is a new registry entry; a
new kind of agent is one more :func:`register`.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Callable

from ..exceptions import ConfigurationError

if TYPE_CHECKING:
    from ..platform.agent_registry import AgentEntry
    from ..platform.app_config import AppConfig

CLAIMS_COPILOT = "lighthouse_poc.agents.claims_copilot"


class AgentUnavailable(ConfigurationError):
    """The agent is not registered, or this process has no runtime that can run it."""


@dataclass(frozen=True)
class AgentDeps:
    profile: Any
    logger: logging.Logger
    config: "AppConfig"  # the settings saved in the app: default model, grounding, cache, Genie
    cache: Any = None  # the semantic cache of the conversation store


@dataclass(frozen=True)
class AgentRuntime:
    name: str
    interface: str  # chat | use_case
    build: Callable[["AgentEntry", AgentDeps], Any] | None = None  # None: its own page runs it


def _claims_copilot(entry: "AgentEntry", deps: AgentDeps) -> Any:
    from .claims_copilot.agent import build_for_entry

    return build_for_entry(entry, deps)


_RUNTIMES: dict[str, AgentRuntime] = {}


def register(runtime: AgentRuntime) -> None:
    _RUNTIMES[runtime.name] = runtime


def unregister(name: str) -> None:
    _RUNTIMES.pop(name, None)


register(AgentRuntime(CLAIMS_COPILOT, "chat", _claims_copilot))
register(AgentRuntime("lighthouse_poc.agents.use_case_studio", "use_case"))


class _Interfaces(Mapping[str, str]):
    """Runtime name to the interface it opens in: what the registry's screens and checks ask for."""

    def __getitem__(self, name: str) -> str:
        return _RUNTIMES[name].interface

    def __iter__(self) -> Iterator[str]:
        return iter(_RUNTIMES)

    def __len__(self) -> int:
        return len(_RUNTIMES)


RUNTIMES = _Interfaces()


def build_agent(entry: "AgentEntry", deps: AgentDeps) -> Any:
    runtime = _RUNTIMES.get(entry.runtime)
    if runtime is None or runtime.build is None:
        raise AgentUnavailable(f"agent {entry.agent_id} has no runtime that answers in the chat")
    return runtime.build(entry, deps)


class AgentPool:
    """One agent per registry entry, rebuilt when the entry, the saved settings or the model routes change."""

    def __init__(
        self,
        profile: Any,
        logger: logging.Logger,
        entry: Callable[[str], "AgentEntry | None"],
        config: Callable[[], "AppConfig"],
        cache: Callable[[], Any] = lambda: None,
    ):
        self._profile, self._logger = profile, logger
        self._entry, self._config, self._cache = entry, config, cache
        self._built: dict[str, tuple[tuple, Any]] = {}

    def get(self, agent_id: str) -> Any:
        from ..platform.agent_registry import DEFAULT_AGENT, DEFAULT_AGENT_ID
        from ..platform.live import live_stamp

        entry = self._entry(agent_id) or (DEFAULT_AGENT if agent_id == DEFAULT_AGENT_ID else None)
        if entry is None:
            raise AgentUnavailable(f"agent {agent_id} is not registered")
        config, cache = self._config(), self._cache()
        stamp = (entry, config, live_stamp(self._profile), id(cache))
        held = self._built.get(agent_id)
        if held is None or held[0] != stamp:
            held = (stamp, build_agent(entry, AgentDeps(self._profile, self._logger, config, cache)))
            self._built[agent_id] = held
        return held[1]

    def clear(self) -> None:
        self._built.clear()


class Cached:
    """A value read at most once per ``seconds``."""

    def __init__(self, read: Callable[[], Any], seconds: float = 60.0, clock: Callable[[], float] | None = None):
        self._read, self._seconds, self._clock = read, seconds, clock or (lambda: time.monotonic())
        self._value: Any = None
        self._until = 0.0

    def __call__(self) -> Any:
        if self._clock() >= self._until:
            self._value, self._until = self._read(), self._clock() + self._seconds
        return self._value


def pool_from_platform(
    profile: Any, logger: logging.Logger, cache: Any = None, app_name: str | None = None
) -> AgentPool:
    """The pool of a process without the app (a worker service): the registry and the settings saved in the app are
    read from the platform store. What cannot be read falls back as in the app: defaults, and the built-in entry."""
    import os

    from ..platform.agent_registry import AgentRegistry
    from ..platform.app_config import AppConfig, merge_rows, read_sql
    from ..platform.queries import queries_for
    from ..platform.runtime import platform_names, platform_sql
    from .claims_copilot.agent import DEFAULT_MODEL

    app_name = app_name or os.environ.get("LIGHTHOUSE_APP_NAME") or "lighthouse-demo-local"
    query, _execute = platform_sql(profile, logger)  # one engine for the process, opened on first use
    base = AppConfig(default_model=DEFAULT_MODEL)

    def settings() -> AppConfig:
        try:
            sql = read_sql(platform_names(profile), app_name, queries_for(profile).dialect)
            return merge_rows(base, query(sql), set(profile.models))
        except Exception as exc:  # table missing, warehouse asleep: the defaults, as the app does
            logger.warning("app_config_unavailable", extra={"error_type": type(exc).__name__})
            return base

    def entries() -> dict:
        registry = AgentRegistry(query, queries_for(profile), logger)
        return {e.agent_id: e for e in registry.entries()[0]}

    read_entries = Cached(entries)
    return AgentPool(profile, logger, lambda agent_id: read_entries().get(agent_id), Cached(settings), lambda: cache)
