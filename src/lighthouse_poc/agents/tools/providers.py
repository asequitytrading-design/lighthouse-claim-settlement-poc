"""Where agent tools find their MCP servers (ToolProvider port, R13 step 4; docs/portability.md port 8).

The copilot's tools are declared by logical name (``get_claim_case``, ``search_guidance``,
``ask_portfolio``) and talk MCP; *which* server answers is a deployment choice made in the profile
(``platform.tool_provider``), never in the tool code:

  databricks_managed_mcp   Databricks managed MCP servers: Unity Catalog functions, Vector Search,
                           Genie (paths derived from the platform names; today's deployment)
  mcp_servers              any MCP servers named in ``platform.mcp_servers`` (tool -> URL), e.g. our
                           own servers on ECS or Snowpark Container Services; a tool without a URL
                           is left out and reported as SKIPPED

A provider returns ``None`` for a tool it cannot serve; the agent then runs without it.
"""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, Mapping
from urllib.parse import urlsplit

from ...exceptions import ConfigurationError
from .mcp_client import McpHttpClient, genie_path, uc_functions_path, vector_search_path

TOOLS = ("get_claim_case", "search_guidance", "ask_portfolio")


@dataclass(frozen=True)
class McpEndpoint:
    host: str
    path: str
    timeout_seconds: float = 45.0

    def client(self, auth: Any, logger: logging.Logger, http: Any = None) -> McpHttpClient:
        return McpHttpClient(self.host, self.path, auth, logger, timeout_seconds=self.timeout_seconds, http=http)


class ToolProvider(ABC):
    """Port: the MCP endpoint behind each logical tool name."""

    key: str = "abstract"

    @abstractmethod
    def endpoint(self, tool: str) -> McpEndpoint | None:
        """The server for ``tool``, or None when this deployment does not offer it."""


class DatabricksManagedMcp(ToolProvider):
    """Databricks managed MCP servers over the platform's Unity Catalog names."""

    key = "databricks_managed_mcp"

    def __init__(self, host: str, names, genie_space_id: str | None = None):
        self.host, self.names, self.genie_space_id = host, names, genie_space_id

    def endpoint(self, tool: str) -> McpEndpoint | None:
        if tool == "get_claim_case":
            return McpEndpoint(self.host, uc_functions_path(self.names.catalog, self.names.claims))
        if tool == "search_guidance":
            return McpEndpoint(self.host, vector_search_path(self.names.catalog, self.names.knowledge))
        if tool == "ask_portfolio":
            return (
                McpEndpoint(self.host, genie_path(self.genie_space_id), timeout_seconds=90)
                if self.genie_space_id
                else None
            )
        raise ConfigurationError(f"unknown tool {tool!r}; known: {', '.join(TOOLS)}")


class ConfiguredMcpServers(ToolProvider):
    """MCP servers by URL from the profile (``platform.mcp_servers``): vendor-neutral."""

    key = "mcp_servers"

    def __init__(self, servers: Mapping[str, str]):
        unknown = sorted(set(servers) - set(TOOLS))
        if unknown:
            raise ConfigurationError(f"platform.mcp_servers: unknown tools {unknown}; known: {', '.join(TOOLS)}")
        self.servers = dict(servers)

    def endpoint(self, tool: str) -> McpEndpoint | None:
        if tool not in TOOLS:
            raise ConfigurationError(f"unknown tool {tool!r}; known: {', '.join(TOOLS)}")
        url = self.servers.get(tool)
        if not url:
            return None
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.netloc:
            raise ConfigurationError(f"platform.mcp_servers.{tool} must be an http(s) URL")
        return McpEndpoint(
            f"{parts.scheme}://{parts.netloc}",
            parts.path or "/",
            timeout_seconds=90 if tool == "ask_portfolio" else 45.0,
        )


def tool_provider_for(profile, names, host: str, genie_space_id: str | None = None) -> ToolProvider:
    """The profile's tool provider (``platform.tool_provider``; Databricks managed MCP when unset)."""
    platform = getattr(profile, "platform", None)
    key = (getattr(platform, "tool_provider", None) or DatabricksManagedMcp.key).lower()
    if key == DatabricksManagedMcp.key:
        return DatabricksManagedMcp(host, names, genie_space_id)
    if key == ConfiguredMcpServers.key:
        return ConfiguredMcpServers(dict(getattr(platform, "mcp_servers", None) or {}))
    raise ConfigurationError(
        f"platform.tool_provider must be one of {[DatabricksManagedMcp.key, ConfiguredMcpServers.key]} (got {key!r})"
    )
