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
from .dialect import PostgresDialect, changed_rows
from .ops_store import OpsStore

ACCESS_TABLES = (
    "organization",
    "principal",
    "principal_identity",
    "role_binding",
    "idp_group_mapping",
    "auth_session",
    "access_audit",
)  # in the order the move copies them; the revision lists them again to drop them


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
    """(query, execute) on the operational store; one engine for the profile, opened on first use."""
    from sqlalchemy import text

    from .ops_jobs import once_per_profile

    store = ops_store_for_access(profile)
    engine = once_per_profile(profile, "access_ops_engine", lambda: store.engine(pre_ping=False))

    def query(sql: str) -> list[dict]:
        with engine.connect() as connection:
            return [dict(r._mapping) for r in connection.execute(text(sql.replace(":", "\\:")))]

    def execute(sql: str) -> int | None:
        with engine.begin() as connection:
            return changed_rows(connection.execute(text(sql.replace(":", "\\:"))))

    logger.info("access_store_ops", extra={"store": store.describe().split(":", 1)[0]})
    return query, execute
