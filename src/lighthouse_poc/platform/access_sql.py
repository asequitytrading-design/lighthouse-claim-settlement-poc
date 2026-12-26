"""The access store on the operational Postgres (PF8, ADR-047): ``(query, execute)`` for ``AccessStore``.

With ``access.store: ops`` the people, bindings, group mappings, sessions and audit are read and written in the
operational store's schema (``lighthouse_ops``; Lakebase on Databricks) instead of the platform store, so the access
part of a request costs a round trip to Postgres and not to a SQL warehouse. The tables are made by ops revision
``ops_0004``; ``lighthouse access store move`` copies the rows of an existing workspace.

The functions have the shape of ``platform.runtime.platform_sql`` so ``AccessStore`` does not know the difference.
"""

from __future__ import annotations

import logging
import threading
from typing import Any, Callable

from ..config import Profile
from ..exceptions import ConfigurationError, LighthouseError
from .dialect import PostgresDialect, changed_rows
from .ops_store import OpsStore


class AccessStoreUnavailable(LighthouseError):
    """The database that keeps people, roles and sessions cannot be reached (``access.store: ops``). Sign-in and every
    access check depend on it, so the notice says so; a missing table is a different failure (the setup is behind)."""


class AccessStoreNotGranted(AccessStoreUnavailable):
    """The database is there, but the app's identity may not use the access tables: ``lighthouse platform ops grant`` has
    not been run for it (or not since the identity changed)."""


def _not_granted(exc: Exception) -> bool:
    original = getattr(exc, "orig", exc)
    return getattr(original, "sqlstate", None) == "42501" or type(original).__name__ == "InsufficientPrivilege"


def ops_store_for_access(profile: Profile) -> OpsStore:
    """The operational store the profile names; ``access.store: ops`` without one is a configuration error."""
    store = OpsStore.configured(profile.ops_store)
    if store is None:
        raise ConfigurationError(
            "access.store ops needs an operational store: set ops_store.kind to postgres or lakebase, "
            "or set access.store to platform"
        )
    return store


def access_queries_for(profile: Profile):
    """The SQL of the access tables in the operational schema, as Postgres writes it."""
    from .access_queries import AccessQueries

    return AccessQueries(mkt=ops_store_for_access(profile).schema, dialect=PostgresDialect())


_lock = threading.Lock()  # its own: ``once_per_profile`` holds one lock and this is called inside its builds
_engines: dict[str, tuple[Profile, Any, Any]] = {}


def _engines_for(profile: Profile, store: OpsStore) -> tuple[Any, Any]:
    """(reads, writes) for one profile object, opened on first use and kept (a different profile object builds anew).

    Reads happen on every request, so their engine does not test a connection before each use; a connection that turns
    out to be gone (Lakebase restarted or scaled to zero) is replaced and the read repeated once. Writes use a second
    engine that tests the connection before it sends the statement: a write is never repeated blindly (the first try
    may have reached the database), and it is rare enough to pay for the test."""
    with _lock:
        entry = _engines.get("access")
        if entry is None or entry[0] is not profile:
            entry = _engines["access"] = (
                profile,
                store.engine(pre_ping=False, autocommit=True),
                store.engine(pre_ping=True, autocommit=True),
            )
        return entry[1], entry[2]


def ops_access_sql(
    profile: Profile, logger: logging.Logger
) -> tuple[Callable[[str], list[dict]], Callable[[str], Any]]:
    """(query, execute) on the operational store; engines for the profile, opened on first use."""
    from sqlalchemy import text

    from .connection import lost_connection

    store = ops_store_for_access(profile)
    reads, writes = _engines_for(profile, store)

    def read(sql: str) -> list[dict]:
        with reads.connect() as connection:
            return [dict(r._mapping) for r in connection.execute(text(sql.replace(":", "\\:")))]

    def _typed(exc: Exception) -> Exception:
        """The typed error for what the person must be told, or the error itself (a missing table stays as it is)."""
        from sqlalchemy.exc import OperationalError

        if _not_granted(exc):
            return AccessStoreNotGranted("the app's identity may not use the access tables")
        if isinstance(exc, OperationalError) or lost_connection(exc):
            return AccessStoreUnavailable("the operational store cannot be reached")
        return exc

    def query(sql: str) -> list[dict]:
        try:
            try:
                return read(sql)
            except Exception as exc:
                if not lost_connection(exc):
                    raise
                logger.info("access_store_reconnect", extra={"store": "ops"})
                return read(sql)  # the pool dropped the dead connection: one more try on a new one
        except Exception as exc:
            raise _typed(exc) from exc

    def execute(sql: str) -> int | None:
        try:
            with writes.begin() as connection:
                return changed_rows(connection.execute(text(sql.replace(":", "\\:"))))
        except Exception as exc:
            raise _typed(exc) from exc

    logger.info("access_store_ops", extra={"store": store.describe().split(":", 1)[0]})
    return query, execute
