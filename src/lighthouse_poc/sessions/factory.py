"""Build the session store and semantic cache for a mode, falling back to SQLite when
Postgres/Lakebase is unreachable (the app keeps serving; health reports the fallback)."""

from __future__ import annotations

import logging
from typing import Any

from ..exceptions import ConfigurationError
from .cache import MemorySemanticCache
from .lakebase import explain
from .store import SqliteSessionStore


def _reason(mode: str, exc: Exception, connector: Any) -> str:
    """Our own messages name what is missing; anything else only by its type (no host, no token, no user)."""
    named = explain(exc, connector.database if connector else "") if mode == "lakebase" else None
    if named:
        return str(named)
    return str(exc) if isinstance(exc, ConfigurationError) else type(exc).__name__


def make_store(mode: str, sqlite_path: str, logger: logging.Logger) -> tuple[Any, Any, str]:
    """(store, cache, effective mode description)."""
    if mode in ("postgres", "lakebase"):
        connector = None
        try:
            from .postgres import Connector, PgSemanticCache, PostgresSessionStore

            connector = Connector.from_env(mode)
            store = PostgresSessionStore(connector)
        except Exception as exc:
            logger.error(
                "session_store_fallback",
                exc_info=True,
                extra={"store": mode, "error_type": type(exc).__name__, "error_category": "session_store"},
            )
            return (
                SqliteSessionStore(sqlite_path),
                MemorySemanticCache(),
                f"sqlite (fallback: {mode} unavailable, {_reason(mode, exc, connector)})",
            )
        try:
            return store, PgSemanticCache(connector), mode
        except Exception as exc:  # the cache is optional: conversations stay where they are (X-103)
            logger.error(
                "semantic_cache_fallback",
                exc_info=True,
                extra={"store": mode, "error_type": type(exc).__name__, "error_category": "semantic_cache"},
            )
            cache = MemorySemanticCache()
            cache.fallback_reason = _reason(mode, exc, connector)
            return store, cache, mode
    return SqliteSessionStore(sqlite_path), MemorySemanticCache(), "sqlite"
