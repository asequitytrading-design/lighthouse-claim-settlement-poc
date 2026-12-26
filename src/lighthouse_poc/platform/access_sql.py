"""The access store on the operational Postgres (PF8, ADR-047): ``(query, execute)`` for ``AccessStore``.

With ``access.store: ops`` the people, bindings, group mappings, sessions and audit are read and written in the
operational store's schema (``lighthouse_ops``; Lakebase on Databricks) instead of the platform store, so the access
part of a request costs a round trip to Postgres and not to a SQL warehouse. The tables are made by ops revision
``ops_0004``; ``lighthouse access store move`` copies the rows of an existing workspace.

The functions have the shape of ``platform.runtime.platform_sql`` so ``AccessStore`` does not know the difference.
"""

from __future__ import annotations

import logging
from typing import Any, Callable

from ..config import Profile
from ..exceptions import ConfigurationError
from .dialect import PostgresDialect
from .ops_sql import OpsSqlErrors, OpsStoreNotGranted, OpsStoreUnavailable, ops_sql
from .ops_store import OpsStore


class AccessStoreUnavailable(OpsStoreUnavailable):
    """The database that keeps people, roles and sessions cannot be reached (``access.store: ops``). Sign-in and every
    access check depend on it, so the notice says so; a missing table is a different failure (the setup is behind)."""


class AccessStoreNotGranted(AccessStoreUnavailable, OpsStoreNotGranted):
    """The database is there, but the app's identity may not use the access tables: ``lighthouse platform ops grant`` has
    not been run for it (or not since the identity changed)."""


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


def ops_access_sql(
    profile: Profile, logger: logging.Logger
) -> tuple[Callable[[str], list[dict]], Callable[[str], Any]]:
    """(query, execute) on the operational store for the access tables (reconnect, typed errors: ``ops_sql``)."""
    store = ops_store_for_access(profile)
    sql = ops_sql(
        profile,
        logger,
        "access",
        store,
        OpsSqlErrors(AccessStoreUnavailable, AccessStoreNotGranted),
        what="the access tables",
    )
    logger.info("access_store_ops", extra={"store": store.describe().split(":", 1)[0]})
    return sql
