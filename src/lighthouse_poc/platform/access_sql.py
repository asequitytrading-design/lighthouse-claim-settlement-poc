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
from ..exceptions import ConfigurationError
from .dialect import PostgresDialect, changed_rows
from .ops_store import OpsStore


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
_engines: dict[str, tuple[Profile, Any]] = {}


def _engine_for(profile: Profile, store: OpsStore) -> Any:
    """One engine per profile object, opened on first use and kept (a different profile object builds anew)."""
    with _lock:
        entry = _engines.get("access")
        if entry is None or entry[0] is not profile:
            entry = _engines["access"] = (profile, store.engine(pre_ping=False, autocommit=True))
        return entry[1]


def ops_access_sql(
    profile: Profile, logger: logging.Logger
) -> tuple[Callable[[str], list[dict]], Callable[[str], Any]]:
    """(query, execute) on the operational store; one engine for the profile, opened on first use."""
    from sqlalchemy import text

    store = ops_store_for_access(profile)
    engine = _engine_for(profile, store)

    def query(sql: str) -> list[dict]:
        with engine.connect() as connection:
            return [dict(r._mapping) for r in connection.execute(text(sql.replace(":", "\\:")))]

    def execute(sql: str) -> int | None:
        with engine.begin() as connection:
            return changed_rows(connection.execute(text(sql.replace(":", "\\:"))))

    logger.info("access_store_ops", extra={"store": store.describe().split(":", 1)[0]})
    return query, execute
