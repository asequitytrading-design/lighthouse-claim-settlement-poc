"""Lakebase status for the app (ADR-027): is the live store connected, and what is in it.

Chat is switched off in the client demo, yet Lakebase stays a visible, working store: this reports
the connection, schema, pgvector extension and table row counts. Names and counts only: no message
text, no credentials. A failure is reported in the result (category), never raised, so health keeps
answering.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from .lakebase import STEPS


def requested_mode(effective_mode: str) -> str:
    """The store the operator asked for, from what make_store built ("sqlite (fallback: lakebase unavailable, ..)")."""
    if effective_mode.startswith("sqlite (fallback: "):
        return effective_mode.split("fallback: ", 1)[1].split(" ", 1)[0]
    return effective_mode


def store_report(effective_mode: str, store: Any = None, cache: Any = None) -> dict:
    """Which conversation store the app runs with, and why (PF7): the fallback is reported, never silent.
    ``survives_restart`` is false for SQLite, whose file is on the app's own disk (lost when a Databricks App
    restarts). With the store and cache: the database in use, the Lakebase step that failed (X-103), and why the
    semantic cache runs in memory."""
    requested = requested_mode(effective_mode)
    fallback = effective_mode != requested
    in_use = "sqlite" if fallback else requested
    report = {"requested": requested, "in_use": in_use, "fallback": fallback, "survives_restart": in_use != "sqlite"}
    if fallback:
        reason = effective_mode.split(f"{requested} unavailable, ", 1)[-1]
        report["reason"] = reason[:-1] if reason.endswith(")") else reason
        _add_step(report, report["reason"])
    if not fallback and getattr(store, "database", None):
        report["database"] = store.database
    if getattr(cache, "fallback_reason", None):
        report["cache_fallback"] = cache.fallback_reason
        _add_step(report, cache.fallback_reason)
    return report


def _add_step(report: dict, reason: str) -> None:
    named = re.match(r"Lakebase (\w+): ", reason)
    if named and named.group(1) in STEPS:
        report["step"] = named.group(1)


def lakebase_status(store: Any, effective_mode: str, logger: logging.Logger | None = None) -> dict:
    """effective_mode: ``settings.session_store`` after make_store (the mode it actually built)."""
    requested = requested_mode(effective_mode)
    status: dict[str, Any] = {
        "requested": requested,
        "backend": store.describe(),
        "fallback": effective_mode != requested,
        "connected": False,
    }
    probe = getattr(store, "probe", None)
    if probe is None:
        status["detail"] = (
            f"Lakebase is not the session store (LIGHTHOUSE_SESSION_STORE={requested})."
            if requested == "sqlite"
            else "Lakebase unavailable: the app fell back to sqlite."
        )
        return status
    try:
        status.update(probe())
        status["connected"] = True
    except Exception as exc:  # health must keep answering
        if logger is not None:
            logger.warning(
                "lakebase_status_failed",
                exc_info=True,
                extra={"error_type": type(exc).__name__, "error_category": "session_store"},
            )
        status["error"] = type(exc).__name__
    return status
