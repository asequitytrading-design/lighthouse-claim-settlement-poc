"""Platform operations as worker schedules and job kinds (spec-async-jobs Q10, QD-1).

Schedules (``lighthouse_poc.jobs.schedules``), which used to be daemon threads of the API process:
- ``gateway.check``: compare the AI gateway with the Agent Registry and repair it (ADR-039), every
  ``gateway.admin.check_seconds`` while the profile manages its gateway;
- ``usage.collect``: Kong's call log into ``gateway_usage`` (B3), every ``platform.usage_collect_seconds`` with
  ``usage_source: kong_log``.

The worker imports this module (``lighthouse_worker.main.KIND_MODULES``); importing it registers everything. What a
round needs (the gateway's state, a warehouse engine) is built once per profile and kept, so a round every 15 seconds
does not open a new engine each time.
"""

from __future__ import annotations

import logging
import threading
from typing import Any, Callable

from ..jobs.schedules import SCHEDULES, Schedule

_lock = threading.Lock()
_built: dict[tuple[int, str], Any] = {}


def _once(profile: Any, what: str, build: Callable[[], Any]) -> Any:
    """``build()`` once per profile object and purpose (a worker keeps one profile for its life)."""
    key = (id(profile), what)
    with _lock:
        if key not in _built:
            _built[key] = build()
        return _built[key]


# ------------------------------------------------------------------ gateway.check
def gateway_check_every(profile: Any) -> float:
    if profile.platform is None or profile.gateway.admin.kind == "none":
        return 0.0
    return float(profile.gateway.admin.check_seconds)


def gateway_check(profile: Any, logger: logging.Logger) -> dict[str, int]:
    from .gateway_agents import gateway_agents_from_profile

    gateway = _once(profile, "gateway", lambda: gateway_agents_from_profile(profile, logger))
    if not gateway.enabled:
        return {"agents": 0}
    r = gateway.check()
    return {"agents": r.agents, "added": r.added, "corrected": r.corrected, "removed": r.removed, "failed": r.failed}


# ------------------------------------------------------------------ usage.collect
def usage_collect_every(profile: Any) -> float:
    platform = profile.platform
    if platform is None or platform.usage_source != "kong_log":
        return 0.0
    return float(platform.usage_collect_seconds)


def usage_collect(profile: Any, logger: logging.Logger) -> Any:
    from .runtime import platform_names, warehouse_engine
    from .usage_source import usage_source_for

    def build():
        names = platform_names(profile)
        return usage_source_for(profile, names, logger), warehouse_engine(profile, names, logger)

    source, engine = _once(profile, "usage", build)
    return source.sync(engine)


GATEWAY_CHECK = SCHEDULES.register(
    Schedule("gateway.check", gateway_check_every, gateway_check, "AI gateway matches the Agent Registry (ADR-039)")
)
USAGE_COLLECT = SCHEDULES.register(
    Schedule("usage.collect", usage_collect_every, usage_collect, "Kong's call log into gateway_usage (B3)")
)
