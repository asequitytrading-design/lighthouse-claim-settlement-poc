"""The gateway's own record of model calls (UsageSource port, R13 step 2; docs/portability.md port 3).

Our usage tables record what the app saw; the gateway records what it served (tokens, status,
latency, requester). The views and the dashboard read only **our** copy, ``<obs>.gateway_usage``
(revision 0004); a UsageSource fills that copy from wherever the gateway keeps its log:

  databricks_system_table   Unity Gateway: MERGE from ``system.ai_gateway.usage`` (GatewayUsageSync)
  kong_log                  Kong: one JSON line per call in a file (platform/kong_usage.py)
  none                      no gateway log available: SKIPPED,
                            the dashboard shows app-recorded calls with ``gateway_confirmed`` false

Chosen by ``platform.usage_source`` in the profile; a new gateway (Kong logs, Bedrock invocation
logs, Snowflake account usage) is one new class that writes the same columns.
"""
from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any

from ..exceptions import ConfigurationError
from .naming import PlatformNames


@dataclass(frozen=True)
class UsageSyncResult:
    status: str          # "synced" | "skipped"
    rows: int
    detail: str


class UsageSource(ABC):
    """Port: copy the gateway's call log into ``<obs>.gateway_usage``."""

    key: str = "abstract"
    label: str = "gateway usage"          # where the rows come from, for messages

    def __init__(self, names: PlatformNames, logger: logging.Logger, lookback_hours: int = 48):
        if lookback_hours < 1:
            raise ValueError("lookback_hours must be >= 1")
        self.names, self.logger, self.lookback_hours = names, logger, int(lookback_hours)

    @property
    def target(self) -> str:
        return f"{self.names.catalog}.{self.names.observability}.gateway_usage"

    @abstractmethod
    def sync(self, engine: Any) -> UsageSyncResult:
        """Copy new gateway rows into the target table (idempotent)."""


class DatabricksSystemTableUsage(UsageSource):
    """Unity Gateway: ``system.ai_gateway.usage`` -> ``gateway_usage`` (incremental MERGE)."""

    key = "databricks_system_table"
    label = "system.ai_gateway.usage"

    def statement(self) -> str:
        from .gateway_usage import GatewayUsageSync
        return GatewayUsageSync(self.names, self.logger, self.lookback_hours).statement()

    def sync(self, engine: Any) -> UsageSyncResult:
        from .gateway_usage import GatewayUsageSync
        rows = GatewayUsageSync(self.names, self.logger, self.lookback_hours).sync(engine)
        return UsageSyncResult("synced", rows, f"{self.label} -> {self.target}: {rows} new rows "
                                               f"(lookback {self.lookback_hours} h)")


class NoUsageSource(UsageSource):
    """No gateway log to copy: reported as SKIPPED, never a failure (capability check)."""

    key = "none"
    label = "no gateway usage source"

    def sync(self, engine: Any) -> UsageSyncResult:
        detail = (f"SKIPPED: platform.usage_source is 'none'; {self.target} is not refreshed and calls show "
                  "gateway_confirmed = false")
        self.logger.info("gateway_usage_sync_skipped", extra={"reason": detail})
        return UsageSyncResult("skipped", 0, detail)


def _kong_log(names: PlatformNames, logger: logging.Logger, lookback_hours: int, platform: Any = None) -> UsageSource:
    from .kong_usage import KongLogUsage
    return KongLogUsage(names, logger, lookback_hours, getattr(platform, "usage_log", None),
                        getattr(platform, "dialect", "postgres"))


USAGE_SOURCES: dict[str, Any] = {c.key: c for c in (DatabricksSystemTableUsage, NoUsageSource)} | {"kong_log": _kong_log}


def usage_source_named(key: str | None, names: PlatformNames, logger: logging.Logger,
                       lookback_hours: int = 48, platform: Any = None) -> UsageSource:
    name = (key or "databricks_system_table").lower()
    if name not in USAGE_SOURCES:
        raise ConfigurationError(f"platform.usage_source must be one of {sorted(USAGE_SOURCES)} (got {key!r})")
    if name == "kong_log":
        return _kong_log(names, logger, lookback_hours, platform)
    return USAGE_SOURCES[name](names, logger, lookback_hours)


def usage_source_for(profile, names: PlatformNames, logger: logging.Logger, lookback_hours: int = 48) -> UsageSource:
    """The profile's usage source (``platform.usage_source``; the Databricks system table when unset)."""
    platform = getattr(profile, "platform", None)
    return usage_source_named(getattr(platform, "usage_source", None), names, logger, lookback_hours, platform)
