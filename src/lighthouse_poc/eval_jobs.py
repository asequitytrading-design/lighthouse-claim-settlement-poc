"""Evaluations as background jobs (spec-async-jobs Q6, QD-1, QD-6).

``eval.run`` runs ``lighthouse eval --json`` for one registered prompt version in a child process: exactly the CLI
path (same spec, scorers, MLflow run, experiment assets and Unity Catalog rows, ADR-008/ADR-016), with its own usage
tracker (activity ``eval``), so it never mixes with the worker's attribution and a crash cannot take the worker down.
Cancel (or the kind's timeout) terminates the child. The job's progress is the CLI's stage and case count, never
prompt or response text. A run whose verdict is BLOCKED succeeds: the verdict is the result, evidence for a reviewer.
When no verdict was produced the job fails with ``eval_no_verdict``; the CLI's last error line goes to the log only.

``eval.traces`` follows a finished run (started by ``eval.run`` as the same person, or by the results page for runs
recorded before Q6 or from the CLI): it loads the run's MLflow traces (each case's request, response and assessments)
once, and keeps them as its result for the results page, which therefore never waits on a trace search. The result
is read only through the prompt's scope and cleared after 30 days (``keep_result_days``, ``jobs.clear_results``).

Fair use: one evaluation running per person and two per organization; the rest wait in order (QD-6). The worker
imports this module (``lighthouse_worker.main.KIND_MODULES``); importing it registers both kinds.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
from typing import Any, Callable

from pydantic import BaseModel, Field, field_validator

from .jobs.context import JobContext, JobResult, WorkerStopping
from .jobs.errors import JobError
from .jobs.kinds import REGISTRY, JobKind

EVAL_RUN = "eval.run"
EVAL_TRACES = "eval.traces"
TRACES_KEEP_DAYS = 30
MAX_TEXT = 20000
CANCEL_POLL_S = 0.5
PARENT_ENV = "LIGHTHOUSE_EXIT_WITH_PARENT"  # the child's worker: the child ends when that process is gone
PARENT_POLL_S = 2.0
PARTIAL_KEEP_MINUTES = 10  # a partial or empty trace load is read again after this (traces can arrive late)
PROGRESS_EVERY_S = 1.0
_PROGRESS = re.compile(r"(\d+)/(\d+)")


class EvalRunFailed(JobError):
    """The evaluation ended without a verdict (``eval_no_verdict``). Not retried: the run may have recorded part of
    its evidence in MLflow, and a second one would be a second run."""

    notice_code = "eval_no_verdict"
    retryable = False


class EvalTracesUnavailable(JobError):
    """The trace search failed (``eval_traces_unavailable``): retried once, then the results page says so and offers to
    load them again; a failure is never kept as the run's traces (Q6 review)."""

    notice_code = "eval_traces_unavailable"
    retryable = True


# ------------------------------------------------------------------ payloads
class EvalRun(BaseModel):
    prompt_name: str = Field(min_length=1)
    version: str = Field(description="a registered version number; drafts are registered first")
    model: str | None = None
    judges: bool = True
    limit: int | None = Field(default=None, ge=1)
    dataset: str | None = None  # None: the use case's golden set; else a Unity Catalog dataset name
    config_id: str | None = None  # a run of this saved configuration (US5)
    config_name: str | None = None
    judge_model: str | None = None  # a judge other than the profile's (an assessment picks one of another family)
    assessment_grant: str | None = Field(default=None, repr=False)  # MM10: set by a model assessment's job only

    @field_validator("version")
    @classmethod
    def _registered(cls, value: str) -> str:
        if not str(value).isdigit():
            raise ValueError("only registered versions can be evaluated; register the draft first")
        return str(value)


class EvalTraces(BaseModel):
    run_id: str = Field(min_length=1)
    prompt_name: str = Field(min_length=1)
    cases: int | None = Field(default=None, ge=0)  # the run's case count: fewer traces is a partial load


def version_resource(prompt_name: str, version: str) -> str:
    """An evaluation's resource: the prompt version it measures (the registry refuses to retire it meanwhile)."""
    return f"{prompt_name}@{version}"


def run_key(request: EvalRun) -> str:
    """The same request twice while the first waits or runs (a double click) is the same job."""
    parts = (request.prompt_name, request.version, request.model, request.judges, request.limit, request.dataset)
    return "|".join(str(p) for p in (*parts, request.config_id, request.judge_model))


# ------------------------------------------------------------------ the child process
def pythonpath() -> str:
    """The child must import lighthouse_poc too: on Databricks Apps the package is put on sys.path by serve.py
    (src/, no install), which a child process does not inherit."""
    package_parent = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # .../src
    existing = os.environ.get("PYTHONPATH", "")
    return os.pathsep.join(p for p in (package_parent, existing) if p)


def eval_command(profile_name: str, request: EvalRun) -> list[str]:
    argv = [
        sys.executable,
        "-m",
        "lighthouse_poc.cli",
        "eval",
        "--profile",
        profile_name,
        "--prompt-name",
        request.prompt_name,
        "--prompt",
        request.version,
        "--json",
    ]
    if request.config_id:  # everything else is fixed by the configuration
        return argv + ["--config", request.config_id, "--model", request.model or ""]
    if request.model:
        argv += ["--model", request.model]
    if request.judge_model:
        argv += ["--judge-model", request.judge_model]
    if not request.judges:
        argv.append("--no-judges")
    if request.limit:
        argv += ["--limit", str(request.limit)]
    if request.dataset:
        argv += ["--dataset", f"mlflow:{request.dataset}"]
    return argv


# Tests replace this to run something other than the CLI (the argv is still built by ``eval_command``).
COMMAND: Callable[[str, EvalRun], list[str]] = eval_command


class StageReader:
    """The CLI's stderr (our notices, MLflow progress bars, JSON logs) as a stage, a case count and the last error
    line. Nothing it keeps is shown to people: the stage and the count become progress, the error goes to the log."""

    def __init__(self, judges: bool):
        self.judges = judges
        self.stage = "starting the evaluation"
        self.done_total: tuple[int, int] | None = None
        self.last_error: str | None = None

    def read(self, raw: str) -> None:
        for line in raw.replace("\r", "\n").splitlines():
            text = line.strip()
            if not text:
                continue
            match = _PROGRESS.search(text)
            if match and ("%" in text or "it/s" in text or "s/it" in text):
                done, total = int(match.group(1)), int(match.group(2))
                if 0 < total <= 10000:
                    self.done_total = (done, total)
                    self.stage = f"scoring cases ({done}/{total})"
                continue
            if text.startswith("evaluating "):
                self.stage = "running the prompt on the golden set" + (" and judging" if self.judges else "")
            elif text.startswith("{") and '"message"' in text:
                try:
                    message = str(json.loads(text).get("message", ""))
                except ValueError:
                    message = ""
                if "recorded" in message or "dataset" in message:
                    self.stage = "recording results (MLflow, Unity Catalog)"
                text = message or text
            if text.lower().startswith("error:") or "Error" in text:
                self.last_error = text[:300]

    @property
    def fraction(self) -> float | None:
        if self.done_total is None:
            return None
        done, total = self.done_total
        return round(min(done / total, 1.0) * 0.9, 3)  # the last tenth is recording


def run_summary(stdout: str) -> dict[str, Any] | None:
    """The candidate's summary from ``lighthouse eval --json``; None when there is no verdict."""
    start = stdout.find("{")
    if start < 0:
        return None
    try:
        result = json.loads(stdout[start:])
    except ValueError:
        return None
    candidate = (result or {}).get("candidate") or {}
    if not candidate.get("run_id"):
        return None
    return {
        "run_id": candidate["run_id"],
        "verdict": candidate.get("verdict"),
        "combined_score": candidate.get("combined_mean"),
        "hard_gate_pass_rate": candidate.get("hard_gate_pass_rate"),
        "cases": len(candidate.get("cases") or []),
    }


def _profile_name(profile: Any) -> str:
    name = getattr(profile, "name", None) or os.environ.get("LIGHTHOUSE_PROFILE")
    if not name:
        raise EvalRunFailed("the worker has no profile to run the evaluation with")
    return str(name)


def exit_with_parent() -> None:
    """In the evaluation's child process (the CLI calls it when ``PARENT_ENV`` is set): end when the worker that
    started it is gone, so a killed worker never leaves a run going while its job is picked again (Q6 review)."""
    parent = os.environ.get(PARENT_ENV, "")
    if not parent.isdigit():
        return

    def watch() -> None:
        while os.getppid() == int(parent):
            time.sleep(PARENT_POLL_S)
        os._exit(3)

    threading.Thread(target=watch, name="exit-with-parent", daemon=True).start()


def _stop(process: subprocess.Popen) -> None:
    """Terminate the child; kill it if it does not stop within ten seconds."""
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(10)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(5)


def _assessment_env(ctx: JobContext, request: EvalRun) -> dict[str, str]:
    """An evaluation an assessment started carries its grant and the person's ID into the child process (MM10, MG-D8)."""
    if not request.assessment_grant:
        return {}
    from .platform.model_assessment.grant import ENV

    return {ENV: request.assessment_grant, "LIGHTHOUSE_PRINCIPAL_ID": ctx.job.principal_id or ""}


def run_evaluation(ctx: JobContext, request: EvalRun) -> JobResult:
    log = {"job_id": ctx.job.job_id, "prompt_name": request.prompt_name, "prompt_version": request.version}
    stages = StageReader(request.judges)
    stdout: list[str] = []
    started = time.monotonic()
    ctx.progress(0.0, stages.stage)
    process = subprocess.Popen(
        COMMAND(_profile_name(ctx.profile), request),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,
        env={
            **os.environ,
            "PYTHONUNBUFFERED": "1",
            "MLFLOW_DISABLE_AGENT_HINT": "1",
            "PYTHONPATH": pythonpath(),
            PARENT_ENV: str(os.getpid()),
            **_assessment_env(ctx, request),
        },
    )
    stopped = threading.Event()

    def watch() -> None:  # cancel, the kind's timeout or a stopping worker: stop the child
        while process.poll() is None:
            if ctx.cancelled or ctx.stopping:
                stopped.set()
                _stop(process)
                return
            time.sleep(CANCEL_POLL_S)

    reader = threading.Thread(target=lambda: stdout.extend(process.stdout or []), daemon=True)
    watcher = threading.Thread(target=watch, daemon=True)
    try:  # whatever ends this handler (a failed progress write included), the child does not outlive it
        reader.start()
        watcher.start()
        shown, last = (stages.stage, stages.fraction), time.monotonic()
        for raw in process.stderr or []:
            stages.read(raw)
            now = (stages.stage, stages.fraction)
            if now != shown and time.monotonic() - last >= PROGRESS_EVERY_S:
                ctx.progress(stages.fraction, stages.stage)
                shown, last = now, time.monotonic()
        code = process.wait()
    finally:
        _stop(process)
        reader.join(5)
        watcher.join(1)
    if stopped.is_set() or ctx.cancelled:
        ctx.raise_if_cancelled()
        if ctx.stopping:  # not the person's cancel: the job goes to the next worker
            raise WorkerStopping(f"job {ctx.job.job_id} handed on: the worker is stopping")
    summary = run_summary("".join(stdout))
    latency_ms = round((time.monotonic() - started) * 1000)
    if summary is None:
        ctx.logger.error(
            "eval_job_no_verdict",
            extra={
                **log,
                "exit_code": code,
                "latency_ms": latency_ms,
                "error_category": "no_verdict",
                "cli_error": stages.last_error,
            },
        )
        raise EvalRunFailed(f"lighthouse eval exited with code {code} without a verdict")
    result = {**summary, **request.model_dump(exclude_none=True, exclude={"assessment_grant"})}  # never the grant
    ctx.logger.info(
        "eval_job_finished",
        extra={**log, "run_id": summary["run_id"], "verdict": summary["verdict"], "latency_ms": latency_ms},
    )
    try:  # the run's traces for the results page, loaded once in the background
        ctx.follow_up(
            EVAL_TRACES,
            {"run_id": summary["run_id"], "prompt_name": request.prompt_name, "cases": summary.get("cases")},
        )
    except Exception:  # noqa: BLE001 - the run is recorded; the page starts the trace job itself when it is missing
        ctx.logger.warning("eval_traces_not_queued", extra={**log, "run_id": summary["run_id"]}, exc_info=True)
    return JobResult(result=result, ref=summary["run_id"])


# ------------------------------------------------------------------ traces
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
    return {
        "name": a.name,
        "value": value,
        "rationale": getattr(a, "rationale", None) or "",
        "kind": "expectation" if expectation is not None else "feedback",
        "source": getattr(source, "source_type", None),
        "source_id": getattr(source, "source_id", None),
        "error": getattr(error, "error_message", None) if error else None,
    }


def trace_row(trace) -> dict:
    info, data = trace.info, trace.data
    tags = dict(getattr(info, "tags", None) or {})
    request = _parse(getattr(data, "request", None))
    if isinstance(request, dict) and set(request) == {"inputs"}:
        request = request["inputs"]
    return {
        "trace_id": info.trace_id,
        "case_id": tags.get("lighthouse.case_id") or (request.get("case_id") if isinstance(request, dict) else None),
        "state": str(getattr(info, "state", "") or getattr(info, "status", "")).split(".")[-1],
        "latency_ms": getattr(info, "execution_duration", None),
        "request": request,
        "response": _parse(getattr(data, "response", None)),
        "assessments": [_assessment(a) for a in (getattr(info, "assessments", None) or [])],
    }


def search_run_traces(run_id: str) -> list:
    """The run's traces from MLflow (up to 500), in the run's own experiment."""
    import mlflow

    experiment = mlflow.get_run(run_id).info.experiment_id
    return mlflow.search_traces(locations=[experiment], run_id=run_id, return_type="list", max_results=500)


# Tests replace this; Unity Catalog trace storage takes tens of seconds per search.
SEARCH: Callable[[str], list] = search_run_traces


def load_traces(ctx: JobContext, request: EvalTraces) -> dict:
    """The run's traces. A failed search fails the job (retried once; the page says so and offers to load again), so
    a passing error is never kept as the traces. A trace that cannot be read is counted, not fatal. ``complete`` says
    whether every case has its trace: only a complete result is kept 30 days (``run_traces``)."""
    log = {"job_id": ctx.job.job_id, "run_id": request.run_id, "prompt_name": request.prompt_name}
    started = time.perf_counter()
    ctx.progress(0.1, "searching the run's traces")
    try:
        traces = SEARCH(request.run_id)
    except Exception as exc:
        ctx.logger.warning("eval_traces_unavailable", extra={**log, "error_type": type(exc).__name__})
        raise EvalTracesUnavailable(f"trace search failed for run {request.run_id}") from exc
    rows: list[dict] = []
    unreadable = 0
    for trace in traces:
        try:
            rows.append(trace_row(trace))
        except Exception as exc:  # noqa: BLE001 - one odd trace: counted and logged, the others are shown
            unreadable += 1
            ctx.logger.warning("eval_trace_unreadable", extra={**log, "error_type": type(exc).__name__})
    rows.sort(key=lambda r: str(r["case_id"]))
    expected = request.cases
    complete = not unreadable and (len(rows) >= expected if expected is not None else bool(rows))
    ctx.logger.info(
        "eval_traces_loaded",
        extra={
            **log,
            "traces": len(rows),
            "expected": expected,
            "unreadable": unreadable,
            "complete": complete,
            "latency_ms": round((time.perf_counter() - started) * 1000),
        },
    )
    return {"status": "ok", "traces": rows, "expected": expected, "unreadable": unreadable, "complete": complete}


def traces_view(result: dict) -> dict:
    """What the job list, its detail and the live feed show of a traces result: counts, never the text (that is read
    only through the results page's route, which checks the prompt's scope)."""
    return {
        "status": result.get("status"),
        "traces": len(result.get("traces") or []),
        "expected": result.get("expected"),
        "unreadable": result.get("unreadable", 0),
        "complete": bool(result.get("complete")),
    }


# ------------------------------------------------------------------ kinds
RUN_KIND = REGISTRY.register(
    JobKind(
        EVAL_RUN,
        EvalRun,
        label="Evaluation",
        permission="eval.run",
        handler=run_evaluation,
        result_kind="reference",
        dedupe=run_key,
        dedupe_while_open=True,  # the same evaluation again after it ended is a new run
        dedupe_per_person=True,  # a colleague's identical request is their own job, which they can follow
        resource_type="prompt_version",
        resource_id=lambda r: version_resource(r.prompt_name, r.version),
        per_person=1,
        per_org=2,
        concurrency_limit=2,  # child processes across all workers: a small app instance is not overloaded
        timeout_seconds=3600,
    )
)
TRACES_KIND = REGISTRY.register(
    JobKind(
        EVAL_TRACES,
        EvalTraces,
        label="Evaluation traces",
        permission="eval.view",
        handler=load_traces,
        result_kind="small",
        result_permission="eval.view",
        result_view=traces_view,  # the text only through the results page's route (the prompt's scope)
        keep_result_days=TRACES_KEEP_DAYS,
        dedupe=lambda r: r.run_id,
        dedupe_while_open=True,  # loaded again once the kept result was cleared
        resource_type="eval_run",
        resource_id=lambda r: r.run_id,
        timeout_seconds=900,
        retries=1,  # a passing search failure is tried once more before the page says so
    )
)
