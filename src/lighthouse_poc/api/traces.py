"""Recent MLflow traces for the Observability page's Traces tab (docs/spec-workspace-v2.md, A6).

Lists the latest traces (evaluation cases, ``lighthouse try``, handoff drafts) from the profile's
experiment and the experiments of recent evaluation runs: name, case, run, state, latency, time
and assessment counts. Request and response bodies stay out of the list; the detail lives in the
MLflow UI (link per trace) and on the evaluation run page. A window of the latest ``limit`` traces
is returned (the UI pages through it); MLflow being unavailable is reported, never raised.

With access enforced a trace is listed only when it belongs to an evaluation run the person can see (X-76):
a trace names no organization itself, so one without such a run is not listed. The search is cached once and
filtered on every request, never cached filtered.
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Callable, Iterable

WINDOW = 100  # the latest traces shown; older ones are in the MLflow UI
SCOPED_DETAIL = "Only traces of evaluation runs you can see are listed."


def only_runs(result: dict, run_ids: set[str]) -> dict:
    """``result`` with the traces of these runs only; nothing else of the others (not their experiments)."""
    if result.get("status") != "ok":
        return result
    traces = [t for t in result["traces"] if t["run_id"] in run_ids]
    experiments = list(dict.fromkeys(t["experiment_id"] for t in traces if t["experiment_id"]))
    return {**result, "traces": traces, "experiments": experiments, "detail": SCOPED_DETAIL}


def unscoped_refused() -> dict:
    """Whose the traces are could not be read: list none, and say so."""
    return {
        "status": "skipped",
        "detail": "Traces cannot be shown right now: the evaluation runs they belong to could not be read.",
        "traces": [],
        "window": WINDOW,
    }


def _millis(info) -> int | None:
    for attr in ("request_time", "timestamp_ms"):
        value = getattr(info, attr, None)
        if value:
            return int(value)
    return None


def trace_summary(trace, experiment_link: Callable[[str | None], str | None]) -> dict:
    info = trace.info
    tags = dict(getattr(info, "tags", None) or {})
    meta = dict(getattr(info, "request_metadata", None) or getattr(info, "trace_metadata", None) or {})
    location = getattr(info, "experiment_id", None) or getattr(
        getattr(info, "trace_location", None), "mlflow_experiment", None
    )
    experiment = getattr(location, "experiment_id", location) if location is not None else None
    assessments = list(getattr(info, "assessments", None) or [])
    failed = 0
    for a in assessments:
        value = getattr(getattr(a, "feedback", None), "value", None)
        if value in (False, "no", "fail", "FAIL", 0):
            failed += 1
    return {
        "trace_id": info.trace_id,
        "name": tags.get("mlflow.traceName") or meta.get("mlflow.traceName"),
        "case_id": tags.get("lighthouse.case_id"),
        "prompt_version": tags.get("lighthouse.prompt_version"),
        "model": tags.get("lighthouse.model"),
        "run_id": meta.get("mlflow.sourceRun") or tags.get("mlflow.sourceRun"),
        "experiment_id": str(experiment) if experiment is not None else None,
        "state": str(getattr(info, "state", "") or getattr(info, "status", "")).split(".")[-1],
        "latency_ms": getattr(info, "execution_duration", None),
        "time_ms": _millis(info),
        "assessments": len(assessments),
        "assessments_failed": failed,
        "mlflow_url": experiment_link(str(experiment) if experiment is not None else None),
    }


class RecentTraces:
    """Cached for a minute: the Traces tab is opened often, MLflow trace search is not cheap."""

    def __init__(
        self,
        search: Callable[[list[str], int], Iterable],
        experiments: Callable[[], list[str]],
        experiment_link: Callable[[str | None], str | None],
        logger: logging.Logger,
        ttl: float = 60.0,
    ):
        self._search, self._experiments, self._link = search, experiments, experiment_link
        self.logger, self._ttl = logger, ttl
        self._cache: tuple[float, dict] | None = None
        self._lock = threading.Lock()

    def recent(self, refresh: bool = False) -> dict:
        with self._lock:
            if not refresh and self._cache and self._cache[0] > time.monotonic():
                return self._cache[1]
        started = time.perf_counter()
        try:
            experiments = [e for e in dict.fromkeys(self._experiments()) if e]
            if not experiments:
                return {
                    "status": "skipped",
                    "detail": "No MLflow experiment is configured or found yet.",
                    "traces": [],
                    "window": WINDOW,
                }
            traces = list(self._search(experiments, WINDOW))
        except Exception as exc:  # MLflow unreachable or no access: show the reason, keep the page usable
            self.logger.warning("recent_traces_unavailable", extra={"error_type": type(exc).__name__})
            return {
                "status": "skipped",
                "detail": f"Traces are unavailable right now ({type(exc).__name__}).",
                "traces": [],
                "window": WINDOW,
            }
        rows = sorted((trace_summary(t, self._link) for t in traces), key=lambda r: r["time_ms"] or 0, reverse=True)
        result = {"status": "ok", "traces": rows[:WINDOW], "window": WINDOW, "experiments": experiments}
        self.logger.info(
            "recent_traces_loaded",
            extra={
                "traces": len(rows),
                "experiments": len(experiments),
                "latency_ms": round((time.perf_counter() - started) * 1000),
            },
        )
        with self._lock:
            self._cache = (time.monotonic() + self._ttl, result)
        return result


def mlflow_search(experiments: list[str], limit: int):
    import mlflow

    return mlflow.search_traces(
        locations=experiments, max_results=limit, order_by=["timestamp_ms DESC"], return_type="list"
    )


def experiment_link(host: str | None, tracking_uri: str | None) -> Callable[[str | None], str | None]:
    """Link to an experiment's traces in the MLflow UI (Databricks workspace or a local server)."""

    def link(experiment_id: str | None) -> str | None:
        if not experiment_id:
            return None
        if host:
            return f"{host.rstrip('/')}/ml/experiments/{experiment_id}/traces"
        if tracking_uri and tracking_uri.startswith("http"):
            return f"{tracking_uri.rstrip('/')}/#/experiments/{experiment_id}/traces"
        return None

    return link
