"""Resolve platform names and the warehouse engine from a profile (CLI, notebook, jobs)."""

from __future__ import annotations

import logging

from ..config import ModelRoute, Profile
from ..exceptions import ConfigurationError
from ..gateway import GatewayChatClient, GatewayEmbeddingClient, build_auth
from .connection import WarehouseEngineFactory
from .dialect import changed_rows
from .naming import PlatformNames
from ..telemetry import instrument_engine


def platform_names(profile: Profile, catalog: str | None = None, prefix: str | None = None) -> PlatformNames:
    if profile.platform is None and not catalog:
        raise ConfigurationError(
            f"Profile '{profile.name}' has no 'platform' section; the AI "
            "Marketplace data platform runs on the databricks profile"
        )
    base = profile.platform
    return PlatformNames(
        catalog=catalog or base.catalog, prefix=base.schema_prefix if prefix is None and base else (prefix or "")
    )


def warehouse_engine(
    profile: Profile,
    names: PlatformNames,
    logger: logging.Logger,
    warehouse_id: str | None = None,
    workspace_client=None,
):
    """The platform store's SQLAlchemy engine for the profile's dialect (PlatformStore port):
    a Databricks SQL warehouse, or ``platform.database_url`` for Postgres."""
    dialect = getattr(profile.platform, "dialect", "databricks") if profile.platform else "databricks"
    if dialect == "postgres":
        return postgres_engine(profile, names, logger)
    configured = profile.platform.warehouse_id if profile.platform else None
    factory = WarehouseEngineFactory(logger, workspace_client=workspace_client)
    return factory.engine(names.catalog, warehouse_id or configured)


def platform_sql(profile: Profile, logger: logging.Logger):
    """(query, execute) on the platform store, for commands outside the app; one engine, opened on first use."""
    from sqlalchemy import text

    engine: list = []

    def connect():
        if not engine:
            engine.append(warehouse_engine(profile, platform_names(profile), logger))
        return engine[0].connect()

    def query(sql: str) -> list[dict]:
        with connect() as connection:
            return [dict(r._mapping) for r in connection.execute(text(sql.replace(":", "\\:")))]

    def execute(sql: str) -> int | None:
        with connect() as connection:
            return changed_rows(connection.execute(text(sql.replace(":", "\\:"))))

    return query, execute


def postgres_engine(profile: Profile, names: PlatformNames, logger: logging.Logger):
    """Postgres platform database. The catalog is the database: queries name tables as
    catalog.schema.table, which Postgres resolves in the connected database only, so the URL's
    database must equal platform.catalog. Autocommit like a SQL warehouse (each statement is
    durable); migrations run each revision in their own transaction (SchemaMigrator)."""
    from sqlalchemy import create_engine
    from sqlalchemy.engine import make_url

    url = profile.platform.database_url if profile.platform else None
    if not url:
        raise ConfigurationError(
            "platform.dialect is postgres but platform.database_url is not set (e.g. LIGHTHOUSE_PLATFORM_DB_URL)"
        )
    database = make_url(url).database
    if database != names.catalog:
        raise ConfigurationError(
            f"platform.catalog ({names.catalog}) must equal the Postgres database in platform.database_url ({database})"
        )
    logger.info("platform_engine_created", extra={"dialect": "postgres", "database": database})
    return instrument_engine(create_engine(url, isolation_level="AUTOCOMMIT", pool_pre_ping=True))


def schema_gap(profile: Profile, logger: logging.Logger) -> tuple[list[str], list[str]] | None:
    """(applied, head) revisions when a Postgres platform store is behind head, else None.

    Postgres only: a local database answers at once, while asking a Databricks SQL warehouse at app
    start would wake it (Free Edition compute). Cannot reach the database: None (the pages say so)."""
    if profile.platform is None or getattr(profile.platform, "dialect", "databricks") != "postgres":
        return None
    from .dialect import dialect_for
    from .migrations import SchemaMigrator

    names = platform_names(profile)
    try:
        engine = postgres_engine(profile, names, logger)
    except ConfigurationError:
        return None
    try:
        migrator = SchemaMigrator(names, logger, engine=engine, dialect=dialect_for(profile))
        current, heads = migrator.current(), migrator.heads()
    except Exception as exc:  # database down or missing: reported where it is used
        logger.warning("platform_schema_unchecked", extra={"error_type": type(exc).__name__})
        return None
    finally:
        engine.dispose()
    return None if current == heads else (current, heads)


def catalog_route(entry, params: dict | None = None, profile: Profile | None = None) -> ModelRoute:
    """A route for a model catalog entry (logical key -> Unity Catalog model service).

    With direct serving endpoints (gateway kind ``databricks_serving``, ADR-027) the catalog's
    ``system.ai.*`` service name means nothing: the profile's own route for that key (the serving
    endpoint name from config/workspace.yaml or SERVING_* variables) is used instead.
    """
    upstream = entry.model_service
    if profile is not None and profile.gateway.kind == "databricks_serving":
        own = profile.models.get(entry.key)
        if own is not None and own.upstream_model:
            upstream = own.upstream_model
    return ModelRoute(alias=entry.key, upstream_model=upstream, params=params or {}, task=entry.task)


def catalog_chat_client(
    profile: Profile, entry, logger: logging.Logger, max_tokens: int = 1024, timeout_seconds: int = 120
):
    from .model_register import require_model  # MM8, MG-D3: a catalog model is called only when the register allows it

    require_model(profile, entry.key, "app" if "app" in entry.roles or not entry.roles else entry.roles[0])
    # reasoning models (qwen3.5) spend tokens before answering: leave room for that
    route = catalog_route(entry, {"temperature": 0, "max_tokens": max_tokens}, profile)
    return GatewayChatClient(
        profile.base_url_for(route),
        route,
        profile.gateway.kind,
        build_auth(profile.gateway.auth),
        logger,
        timeout_seconds=timeout_seconds,
        max_retries=1,
    )


def catalog_embedding_client(profile: Profile, entry, logger: logging.Logger, timeout_seconds: int = 120):
    from .model_register import require_model  # MM8, MG-D3

    require_model(profile, entry.key, "embedding")
    route = catalog_route(entry, profile=profile)
    return GatewayEmbeddingClient(
        profile.base_url_for(route),
        route,
        profile.gateway.kind,
        build_auth(profile.gateway.auth),
        logger,
        timeout_seconds=timeout_seconds,
        max_retries=1,
    )
