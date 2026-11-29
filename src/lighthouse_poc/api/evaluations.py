"""Evaluation runs behind the demo UI, modelled on the MLflow evaluation view.

  runs        every ``lighthouse eval`` run from Unity Catalog (``eval_run``) with its latest
              review decision (``release_decision``): the runs table
  run         one run: Unity Catalog summary + per case/criterion scores (``eval_case_result``)
              + the MLflow run's parameters, metrics and tags (overview tab)
  run_traces  per case: request, response and every assessment with its rationale, read from
              the MLflow traces of the run (evaluation results tab). Trace search on Unity
              Catalog trace storage takes tens of seconds, so results are cached and the UI
              loads them separately; a workspace without trace access reports SKIPPED.

The verdict is evidence for a human reviewer, never an approval.
"""
from __future__ import annotations

import json
import logging
import threading
import time
from typing import Any, Callable

TRACE_TTL = 600.0
MAX_TEXT = 20000


def _parse(value: Any) -> Any:
    """Trace request/response: JSON text (possibly JSON inside a JSON string) -> object."""
    for _ in range(2):
        if not isinstance(value, str):
            break
        try:
            value = json.loads(value)
        except ValueError:
            break
    if isinstance(value, str) and len(value) > MAX_TEXT:
        return value[:MAX_TEXT] + "…"
    return value


def _assessment(a) -> dict:
    feedback = getattr(a, "feedback", None)
    expectation = getattr(a, "expectation", None)
    value = feedback.value if feedback is not None else expectation.value if expectation is not None else None
    error = getattr(feedback, "error", None) if feedback is not None else None
    source = getattr(a, "source", None)
    return {"name": a.name, "value": value, "rationale": getattr(a, "rationale", None) or "",
            "kind": "expectation" if expectation is not None else "feedback",
            "source": getattr(source, "source_type", None), "source_id": getattr(source, "source_id", None),
            "error": getattr(error, "error_message", None) if error else None}


def trace_row(trace) -> dict:
    info, data = trace.info, trace.data
    tags = dict(getattr(info, "tags", None) or {})
    request = _parse(getattr(data, "request", None))
    if isinstance(request, dict) and set(request) == {"inputs"}:
        request = request["inputs"]
    duration = getattr(info, "execution_duration", None)
    return {"trace_id": info.trace_id, "case_id": tags.get("lighthouse.case_id") or
            (request.get("case_id") if isinstance(request, dict) else None),
            "state": str(getattr(info, "state", "") or getattr(info, "status", "")).split(".")[-1],
            "latency_ms": duration, "request": request,
            "response": _parse(getattr(data, "response", None)),
            "assessments": [_assessment(a) for a in (getattr(info, "assessments", None) or [])]}


class EvaluationService:
    def __init__(self, query: Callable[..., list[dict]], obs: Callable[[], str],
                 mkt: Callable[[], str], logger: logging.Logger, host: str | None = None,
                 client=None, search_traces: Callable[..., list] | None = None):
        self._query, self._obs, self._mkt = query, obs, mkt
        self.logger, self.host = logger, host
        self._client = client
        self._search_traces = search_traces
        self._traces: dict[str, tuple[float, dict]] = {}
        self._loading: dict[str, threading.Event] = {}
        self._lock = threading.Lock()

    @property
    def client(self):
        if self._client is None:
            import mlflow
            self._client = mlflow.MlflowClient()
        return self._client

    def mlflow_url(self, row: dict) -> str | None:
        if not (self.host and row.get("experiment_id")):
            return None
        return f"{self.host}/ml/experiments/{row['experiment_id']}/runs/{row['run_id']}"

    # ------------------------------------------------------------ runs table
    def runs(self, limit: int = 50) -> list[dict]:
        limit = max(1, min(int(limit), 500))
        rows = self._query(f"""
            SELECT run_id, experiment_id, use_case_id, prompt_name, prompt_version, model_key,
                   model_service, judge_model_key, dataset_name, dataset_version, eval_spec,
                   scorer_version, cases, combined_score, verdict, git_commit, started_at, finished_at
            FROM {self._obs()}.eval_run ORDER BY finished_at DESC LIMIT {limit}""")
        decisions = self._decisions([r["run_id"] for r in rows])
        return [{**r, "mlflow_url": self.mlflow_url(r), "review": decisions.get(r["run_id"])} for r in rows]

    def _decisions(self, run_ids: list[str]) -> dict[str, dict]:
        """Latest release decision per evaluation run (empty when the table is unavailable)."""
        if not run_ids:
            return {}
        ids = ", ".join(f"'{_safe(r)}'" for r in run_ids)
        try:
            rows = self._query(f"""
                SELECT eval_run_id, decision, reviewer, decided_at, prompt_version FROM (
                  SELECT *, row_number() OVER (PARTITION BY eval_run_id ORDER BY decided_at DESC) AS rn
                  FROM {self._mkt()}.release_decision WHERE eval_run_id IN ({ids})) WHERE rn = 1""")
        except Exception as exc:
            self.logger.warning("release_decision_lookup_failed", extra={"error_type": type(exc).__name__})
            return {}
        return {r["eval_run_id"]: {k: r[k] for k in ("decision", "reviewer", "decided_at", "prompt_version")}
                for r in rows}

    def runs_for_version(self, name: str, version: str | None) -> list[dict]:
        name = _safe(name)
        where = f"prompt_name = '{name}'" + (f" AND prompt_version = '{_safe(version)}'" if version else "")
        rows = self._query(f"""
            SELECT run_id, experiment_id, prompt_version, model_key, judge_model_key, dataset_name,
                   dataset_version, cases, combined_score, verdict, scorer_version, finished_at
            FROM {self._obs()}.eval_run WHERE {where} ORDER BY finished_at DESC LIMIT 50""")
        decisions = self._decisions([r["run_id"] for r in rows])
        return [{**r, "mlflow_url": self.mlflow_url(r), "review": decisions.get(r["run_id"])} for r in rows]

    # ------------------------------------------------------------ one run (overview)
    def run(self, run_id: str) -> dict:
        run_id = _safe(run_id)
        runs = self._query(f"SELECT * FROM {self._obs()}.eval_run WHERE run_id = '{run_id}'")
        if not runs:
            return {}
        cases = self._query(f"""
            SELECT case_id, criterion, kind, value, score, passed, trace_id
            FROM {self._obs()}.eval_case_result WHERE run_id = '{run_id}'
            ORDER BY case_id, kind, criterion""")
        summary = runs[0]
        mlflow_run = self._mlflow_run(run_id)
        return {"run": {**summary, "mlflow_url": self.mlflow_url(summary),
                        "review": self._decisions([run_id]).get(run_id)},
                "cases": cases, "criteria": criteria_rates(cases), "per_case": per_case(cases),
                "mlflow": mlflow_run}

    def _mlflow_run(self, run_id: str) -> dict:
        try:
            run = self.client.get_run(run_id)
        except Exception as exc:
            return {"status": "skipped", "detail": f"MLflow run unavailable ({type(exc).__name__})"}
        tags = {k: v for k, v in run.data.tags.items() if not k.startswith("mlflow.") or k == "mlflow.runName"}
        return {"status": "ok", "run_name": run.info.run_name, "state": run.info.status,
                "params": dict(sorted(run.data.params.items())),
                "metrics": dict(sorted(run.data.metrics.items())), "tags": dict(sorted(tags.items())),
                "start_ms": run.info.start_time, "end_ms": run.info.end_time}

    # ------------------------------------------------------------ traces (evaluation results)
    def run_traces(self, run_id: str, wait: bool = True) -> dict:
        run_id = _safe(run_id)
        hit = self._traces.get(run_id)
        if hit and hit[0] > time.monotonic():
            return hit[1]
        with self._lock:
            event = self._loading.get(run_id)
            owner = event is None
            if owner:
                event = self._loading[run_id] = threading.Event()
        if not owner:
            if wait:
                event.wait(120)
            hit = self._traces.get(run_id)
            return hit[1] if hit else {"status": "loading", "traces": []}
        try:
            result = self._load_traces(run_id)
            self._traces[run_id] = (time.monotonic() + TRACE_TTL, result)
            return result
        finally:
            with self._lock:
                self._loading.pop(run_id, None)
            event.set()

    def prefetch(self, run_ids: list[str]) -> None:
        """Warm the trace cache (warm-up before a demo) without blocking."""
        for run_id in run_ids:
            threading.Thread(target=self.run_traces, args=(run_id, False), daemon=True,
                             name=f"traces-{run_id[:8]}").start()

    def _load_traces(self, run_id: str) -> dict:
        started = time.perf_counter()
        runs = self._query(f"SELECT experiment_id FROM {self._obs()}.eval_run WHERE run_id = '{run_id}'")
        experiment = runs[0]["experiment_id"] if runs else None
        try:
            if self._search_traces is not None:
                traces = self._search_traces(experiment, run_id)
            else:
                import mlflow
                traces = mlflow.search_traces(locations=[experiment] if experiment else None,
                                              run_id=run_id, return_type="list", max_results=500)
        except Exception as exc:
            self.logger.warning("eval_traces_unavailable", extra={"run_id": run_id, "error_type": type(exc).__name__})
            return {"status": "skipped", "detail": f"traces unavailable ({type(exc).__name__})", "traces": []}
        rows = sorted((trace_row(t) for t in traces), key=lambda r: str(r["case_id"]))
        self.logger.info("eval_traces_loaded", extra={"run_id": run_id, "traces": len(rows),
                                                      "latency_ms": round((time.perf_counter() - started) * 1000)})
        return {"status": "ok", "traces": rows}


def criteria_rates(cases: list[dict]) -> list[dict]:
    """Pass rate per criterion (like MLflow's per-scorer summary)."""
    grouped: dict[tuple[str, str], list[dict]] = {}
    for row in cases:
        if row.get("kind") == "combined":
            continue
        grouped.setdefault((row.get("kind"), row.get("criterion")), []).append(row)
    out = []
    for (kind, criterion), rows in grouped.items():
        judged = [r for r in rows if r.get("passed") is not None]
        scores = [r["score"] for r in rows if r.get("score") is not None]
        out.append({"kind": kind, "criterion": criterion, "cases": len(rows),
                    "pass_rate": (sum(bool(r["passed"]) for r in judged) / len(judged)) if judged else None,
                    "mean_score": (sum(scores) / len(scores)) if scores else None})
    order = {"gate": 0, "rubric": 1, "judge": 2}
    return sorted(out, key=lambda r: (order.get(r["kind"], 3), r["criterion"]))


def per_case(cases: list[dict]) -> list[dict]:
    """One row per case: combined score, hard-gate pass and failed criteria."""
    rows: dict[str, dict] = {}
    for r in cases:
        row = rows.setdefault(r["case_id"], {"case_id": r["case_id"], "trace_id": r.get("trace_id"),
                                             "combined": None, "hard_pass": True, "failed": [], "scores": {}})
        if r.get("kind") == "combined":
            row["combined"] = r.get("score")
            continue
        row["scores"][f"{r['kind']}_{r['criterion']}"] = {"value": r.get("value"), "score": r.get("score"),
                                                         "passed": r.get("passed")}
        if r.get("passed") is False:
            row["failed"].append(f"{r['kind']}:{r['criterion']}")
            if r.get("kind") == "gate":
                row["hard_pass"] = False
    return list(rows.values())


def _safe(value: str) -> str:
    cleaned = "".join(ch for ch in str(value) if ch.isalnum() or ch in "_-.")
    if cleaned != str(value) or not cleaned:
        raise ValueError("invalid identifier")
    return cleaned
