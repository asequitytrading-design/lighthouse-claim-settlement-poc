"""Evaluation runs behind the demo UI, modelled on the MLflow evaluation view.

  runs        every ``lighthouse eval`` run from Unity Catalog (``eval_run``) with its latest
              review decision (``release_decision``): the runs table
  run         one run: Unity Catalog summary + per case/criterion scores (``eval_case_result``)
              + the MLflow run's parameters, metrics and tags (overview tab)
  traces      per case: request, response and every assessment with its rationale, from the
              run's MLflow traces: loaded once by an ``eval.traces`` job (Q6, ``eval_jobs``),
              which the results page reads (``Services.run_traces``); a workspace without
              trace access reports SKIPPED.

The verdict is evidence for a human reviewer, never an approval.
"""

from __future__ import annotations

import logging
from typing import Callable

from ..platform.queries import PlatformQueries, RunFilters

# Trace rows are built in core, where the ``eval.traces`` job loads them (Q6); the old names stay here.
from ..eval_jobs import MAX_TEXT, _assessment, _parse, trace_row  # noqa: E402,F401


class EvaluationService:
    def __init__(
        self,
        query: Callable[..., list[dict]],
        obs: Callable[[], str],
        mkt: Callable[[], str],
        logger: logging.Logger,
        host: str | None = None,
        client=None,
        queries: Callable[[], PlatformQueries] | None = None,
    ):
        self._query, self._obs, self._mkt = query, obs, mkt
        # PlatformStore port (R13): the SQL comes from named queries in the profile's dialect
        self._queries = queries or (lambda: PlatformQueries(obs=self._obs(), mkt=self._mkt()))
        self.logger, self.host = logger, host
        self._client = client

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
        """The latest runs (no filters): warm-up and callers that want a plain list."""
        return self.runs_page(RunFilters(), limit, 0)["runs"]

    def runs_page(self, filters: RunFilters, limit: int = 10, offset: int = 0) -> dict:
        """One page of the runs table, filtered before paging (R14): rows, total and facets."""
        q = self._queries()
        rows = self._query(q.eval_runs_page(filters, limit, offset))
        if offset == 0 and len(rows) < limit:
            total = len(rows)  # the whole result fits on page 1
        else:
            counted = self._query(q.eval_runs_count(filters))
            total = int(counted[0]["total"]) if counted else len(rows)
        decisions = self._decisions([r["run_id"] for r in rows])
        return {
            "runs": [{**r, "mlflow_url": self.mlflow_url(r), "review": decisions.get(r["run_id"])} for r in rows],
            "total": total,
            "limit": limit,
            "offset": offset,
        }

    def run_facets(self) -> dict[str, list[str]]:
        """Filter choices over every run (prompt short names, versions, models, verdicts)."""
        rows = self._query(self._queries().eval_run_facets())
        uniq = lambda f: sorted({str(v) for v in (f(r) for r in rows) if v not in (None, "")})
        return {
            "prompt": uniq(lambda r: str(r.get("prompt_name") or "").split(".")[-1]),
            "version": uniq(lambda r: r.get("prompt_version")),
            "model": uniq(lambda r: r.get("model_key")),
            "verdict": uniq(lambda r: r.get("verdict")),
        }

    def _decisions(self, run_ids: list[str]) -> dict[str, dict]:
        """Latest release decision per evaluation run (empty when the table is unavailable)."""
        if not run_ids:
            return {}
        try:
            rows = self._query(self._queries().latest_decisions([_safe(r) for r in run_ids]))
        except Exception as exc:
            self.logger.warning("release_decision_lookup_failed", extra={"error_type": type(exc).__name__})
            return {}
        return {
            r["eval_run_id"]: {k: r[k] for k in ("decision", "reviewer", "decided_at", "prompt_version")} for r in rows
        }

    def runs_for_version(self, name: str, version: str | None) -> list[dict]:
        rows = self._query(self._queries().eval_runs_for_version(_safe(name), _safe(version) if version else None))
        decisions = self._decisions([r["run_id"] for r in rows])
        return [{**r, "mlflow_url": self.mlflow_url(r), "review": decisions.get(r["run_id"])} for r in rows]

    # ------------------------------------------------------------ one run (overview)
    def run(self, run_id: str) -> dict:
        run_id = _safe(run_id)
        q = self._queries()
        runs = self._query(q.eval_run(run_id))
        if not runs:
            return {}
        cases = self._query(q.eval_case_results(run_id))
        summary = runs[0]
        mlflow_run = self._mlflow_run(run_id)
        return {
            "run": {**summary, "mlflow_url": self.mlflow_url(summary), "review": self._decisions([run_id]).get(run_id)},
            "cases": cases,
            "criteria": criteria_rates(cases),
            "per_case": per_case(cases),
            "mlflow": mlflow_run,
        }

    def _mlflow_run(self, run_id: str) -> dict:
        try:
            run = self.client.get_run(run_id)
        except Exception as exc:
            return {"status": "skipped", "detail": f"MLflow run unavailable ({type(exc).__name__})"}
        tags = {k: v for k, v in run.data.tags.items() if not k.startswith("mlflow.") or k == "mlflow.runName"}
        return {
            "status": "ok",
            "run_name": run.info.run_name,
            "state": run.info.status,
            "params": dict(sorted(run.data.params.items())),
            "metrics": dict(sorted(run.data.metrics.items())),
            "tags": dict(sorted(tags.items())),
            "start_ms": run.info.start_time,
            "end_ms": run.info.end_time,
        }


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
        out.append(
            {
                "kind": kind,
                "criterion": criterion,
                "cases": len(rows),
                "pass_rate": (sum(bool(r["passed"]) for r in judged) / len(judged)) if judged else None,
                "mean_score": (sum(scores) / len(scores)) if scores else None,
            }
        )
    order = {"gate": 0, "rubric": 1, "judge": 2}
    return sorted(out, key=lambda r: (order.get(r["kind"], 3), r["criterion"]))


def per_case(cases: list[dict]) -> list[dict]:
    """One row per case: combined score, hard-gate pass and failed criteria."""
    rows: dict[str, dict] = {}
    for r in cases:
        row = rows.setdefault(
            r["case_id"],
            {
                "case_id": r["case_id"],
                "trace_id": r.get("trace_id"),
                "combined": None,
                "hard_pass": True,
                "failed": [],
                "scores": {},
            },
        )
        if r.get("kind") == "combined":
            row["combined"] = r.get("score")
            continue
        row["scores"][f"{r['kind']}_{r['criterion']}"] = {
            "value": r.get("value"),
            "score": r.get("score"),
            "passed": r.get("passed"),
        }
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
