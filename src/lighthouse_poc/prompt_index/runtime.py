"""Builds the index of a profile and installs it in the process (PF12).

Called where a process starts for real: the API (``create_app`` without injected services), the worker and the command
line. ``None`` (and a no-op helper) where the profile has no operational store or the index is switched off.
"""

from __future__ import annotations

import logging
from typing import Any

from . import changes
from .indexer import PromptIndexer, prompt_filter_for
from .port import NullPromptIndex, PromptIndex
from .postgres import PostgresPromptIndex


def build_index(profile: Any, logger: logging.Logger) -> PromptIndex:
    """The index the profile asks for: Postgres on the operational store, or one that does nothing."""
    config = getattr(profile, "prompt_index", None)
    if config is None or not config.enabled or profile.ops_store.kind == "none":
        return NullPromptIndex()
    from ..platform.ops_sql import ops_sql
    from ..platform.ops_store import OpsStore

    store = OpsStore.configured(profile.ops_store)
    if store is None:
        return NullPromptIndex()
    query, execute = ops_sql(profile, logger, "prompt_index", store, what="the prompt index")
    return PostgresPromptIndex(query, execute, store.schema)


def build_indexer(profile: Any, logger: logging.Logger) -> PromptIndexer | None:
    index = build_index(profile, logger)
    if not index.enabled:
        return None
    import mlflow

    from ..prompt_registry import MLflowPromptRegistry

    seconds = profile.prompt_index.check_seconds
    return PromptIndexer(
        MLflowPromptRegistry(logger),
        mlflow.MlflowClient(),
        index,
        logger,
        prompt_filter=prompt_filter_for(profile),
        configured=profile.prompt_name,
        # a prompt is due a little before the next round, so a round never skips one that is nearly five minutes old
        stale_seconds=max(30.0, seconds * 0.8) if seconds > 0 else 300.0,
    )


def install_for(profile: Any, logger: logging.Logger) -> PromptIndexer | None:
    """Build and install; a profile that cannot build one leaves the process without (logged once, pages read MLflow)."""
    try:
        indexer = build_indexer(profile, logger)
    except Exception as exc:
        logger.warning("prompt_index_unavailable", extra={"error_type": type(exc).__name__})
        indexer = None
    changes.install(indexer)
    return indexer
