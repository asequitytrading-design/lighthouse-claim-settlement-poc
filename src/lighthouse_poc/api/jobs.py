"""Evaluation jobs started from the demo UI.

A job runs ``lighthouse eval --json`` for one registered prompt version in a child process:
exactly the CLI path (same spec, scorers, MLflow run, experiment assets and Unity Catalog rows,
ADR-008/ADR-016), with its own usage tracker (activity ``eval``), so it never mixes with the
app's chat attribution (the tracker is process-wide, ADR-015) and a crash cannot take the app
down. One job runs at a time; later ones wait in a queue. Jobs live in memory (an app restart
forgets them; their MLflow runs remain).

Status: queued -> running -> finished | blocked | failed | cancelled. ``blocked`` is a completed
run whose verdict is BLOCKED (the CLI exits 1 for it); ``failed`` means no verdict was produced.
"""

from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import sys
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from typing import Callable

QUEUED, RUNNING, FINISHED, BLOCKED, FAILED, CANCELLED = (
    "queued",
    "running",
    "finished",
    "blocked",
    "failed",
    "cancelled",
)
DONE = {FINISHED, BLOCKED, FAILED, CANCELLED}
_PROGRESS = re.compile(r"(\d+)/(\d+)")
_NOISE = re.compile(r"^\s*$|it/s\]|s/it\]")
LOG_LINES = 200


@dataclass
class EvalJob:
    job_id: str
    prompt_name: str
    version: str
    model: str | None
    judges: bool
    limit: int | None
    requested_by: str | None
    dataset: str | None = None  # None = the use case's golden set; else a UC dataset name
    config_id: str | None = None  # a run of this saved configuration (US5)
    config_name: str | None = None
    status: str = QUEUED
    created_at: float = field(default_factory=time.time)
    started_at: float | None = None
    finished_at: float | None = None
    phase: str = "waiting for the previous evaluation"
    progress: tuple[int, int] | None = None
    log: deque = field(default_factory=lambda: deque(maxlen=LOG_LINES))
    run_id: str | None = None
    verdict: str | None = None
    combined_score: float | None = None
    hard_gate_pass_rate: float | None = None
    cases: int | None = None
    error: str | None = None
    process: subprocess.Popen | None = field(default=None, repr=False)

    def as_dict(self, with_log: bool = False) -> dict:
        now = time.time()
        elapsed = ((self.finished_at or now) - self.started_at) if self.started_at else None
        body = {
            k: getattr(self, k)
            for k in (
                "job_id",
                "prompt_name",
                "version",
                "model",
                "judges",
                "limit",
                "requested_by",
                "dataset",
                "config_id",
                "config_name",
                "status",
                "created_at",
                "started_at",
                "finished_at",
                "phase",
                "run_id",
                "verdict",
                "combined_score",
                "hard_gate_pass_rate",
                "cases",
                "error",
            )
        }
        body["elapsed_s"] = round(elapsed, 1) if elapsed is not None else None
        body["progress"] = list(self.progress) if self.progress else None
        body["done"] = self.status in DONE
        if with_log:
            body["log"] = list(self.log)
        return body


def _pythonpath() -> str:
    """The child must import lighthouse_poc too: on Databricks Apps the package is put on sys.path
    by serve.py (src/, no install), which a child process does not inherit."""
    package_parent = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # .../src
    package_parent = os.path.dirname(package_parent)
    existing = os.environ.get("PYTHONPATH", "")
    return os.pathsep.join(p for p in (package_parent, existing) if p)


class EvalJobRunner:
    """Queue + worker thread. ``command`` builds the argv for a job (injectable for tests)."""

    def __init__(
        self,
        profile_name: str,
        logger: logging.Logger,
        command: Callable[[EvalJob], list[str]] | None = None,
        on_done: Callable[[EvalJob], None] | None = None,
        env: dict | None = None,
        timeout_s: float = 3600,
    ):
        self.profile_name, self.logger = profile_name, logger
        self._command = command or self.default_command
        self._on_done = on_done or (lambda job: None)
        self._env = env
        self._timeout = timeout_s
        self.jobs: dict[str, EvalJob] = {}
        self._queue: deque[str] = deque()
        self._cv = threading.Condition()
        self._worker: threading.Thread | None = None

    def default_command(self, job: EvalJob) -> list[str]:
        argv = [
            sys.executable,
            "-m",
            "lighthouse_poc.cli",
            "eval",
            "--profile",
            self.profile_name,
            "--prompt-name",
            job.prompt_name,
            "--prompt",
            job.version,
            "--json",
        ]
        if job.config_id:  # everything else is fixed by the configuration
            return argv + ["--config", job.config_id, "--model", job.model]
        if job.model:
            argv += ["--model", job.model]
        if not job.judges:
            argv.append("--no-judges")
        if job.limit:
            argv += ["--limit", str(job.limit)]
        if job.dataset:
            argv += ["--dataset", f"mlflow:{job.dataset}"]
        return argv

    # ------------------------------------------------------------ public
    def submit(
        self,
        prompt_name: str,
        version: str,
        model: str | None,
        judges: bool,
        limit: int | None,
        requested_by: str | None = None,
        dataset: str | None = None,
        config_id: str | None = None,
        config_name: str | None = None,
    ) -> EvalJob:
        if not str(version).isdigit():
            raise ValueError("only registered versions can be evaluated from the app; register the draft first")
        duplicate = next(
            (
                j
                for j in self.jobs.values()
                if j.status not in DONE
                and j.prompt_name == prompt_name
                and j.version == str(version)
                and j.model == model
                and j.judges == judges
                and j.limit == limit
                and j.dataset == dataset
                and j.config_id == config_id
            ),
            None,
        )
        if duplicate:
            return duplicate  # double click: same job, not a second run
        job = EvalJob(
            uuid.uuid4().hex[:12],
            prompt_name,
            str(version),
            model,
            judges,
            limit,
            requested_by,
            dataset,
            config_id,
            config_name,
        )
        with self._cv:
            self.jobs[job.job_id] = job
            self._queue.append(job.job_id)
            if self._worker is None or not self._worker.is_alive():
                self._worker = threading.Thread(target=self._work, name="eval-jobs", daemon=True)
                self._worker.start()
            self._cv.notify()
        self.logger.info(
            "eval_job_queued",
            extra={
                "job_id": job.job_id,
                "prompt_name": prompt_name,
                "prompt_version": job.version,
                "model_key": model,
                "kpi_name": "eval_jobs_started_from_app",
                "kpi_value": 1,
            },
        )
        return job

    def cancel(self, job_id: str) -> EvalJob:
        job = self.jobs[job_id]
        with self._cv:
            if job.status == QUEUED:
                self._queue.remove(job_id)
                job.status, job.phase, job.finished_at = CANCELLED, "cancelled before it started", time.time()
                return job
        if job.status == RUNNING and job.process is not None:
            job.phase = "cancelling…"
            job.process.terminate()
            job.status = CANCELLED  # the worker keeps this status when the process exits
        return job

    def list(self, limit: int | None = 20) -> list[dict]:
        jobs = sorted(self.jobs.values(), key=lambda j: j.created_at, reverse=True)[:limit]
        return [j.as_dict() for j in jobs]

    def active(self) -> list[dict]:
        return [j.as_dict() for j in self.jobs.values() if j.status not in DONE]

    # ------------------------------------------------------------ worker
    def _work(self) -> None:
        while True:
            with self._cv:
                while not self._queue:
                    if not self._cv.wait(timeout=300):
                        self._worker = None
                        return
                job = self.jobs[self._queue.popleft()]
            self._run(job)

    def _run(self, job: EvalJob) -> None:
        job.status, job.started_at, job.phase = RUNNING, time.time(), "starting the evaluation"
        stdout_lines: list[str] = []
        try:
            job.process = subprocess.Popen(
                self._command(job),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1,
                env={
                    **os.environ,
                    **(self._env or {}),
                    "PYTHONUNBUFFERED": "1",
                    "MLFLOW_DISABLE_AGENT_HINT": "1",
                    "PYTHONPATH": _pythonpath(),
                },
            )
            reader = threading.Thread(target=lambda: stdout_lines.extend(job.process.stdout), daemon=True)
            reader.start()
            for raw in job.process.stderr:
                self._observe(job, raw)
            job.process.wait(timeout=self._timeout)
            reader.join(5)
            code = job.process.returncode
        except Exception as exc:  # could not start or timed out
            if job.process and job.process.poll() is None:
                job.process.kill()
            code, job.error = -1, f"{type(exc).__name__}: {exc}"[:300]
        job.finished_at = time.time()
        if job.status == CANCELLED:
            job.phase = "cancelled"
        else:
            self._finish(job, code, "".join(stdout_lines))
        job.process = None
        self.logger.info(
            "eval_job_finished",
            extra={
                "job_id": job.job_id,
                "prompt_name": job.prompt_name,
                "prompt_version": job.version,
                "run_id": job.run_id,
                "status": job.status,
                "verdict": job.verdict,
                "latency_ms": round((job.finished_at - job.started_at) * 1000),
                "error_category": None if job.status in (FINISHED, BLOCKED) else job.status,
            },
        )
        try:
            self._on_done(job)
        except Exception:  # cache refresh only; never fail the job
            self.logger.warning("eval_job_on_done_failed", exc_info=True)

    def _observe(self, job: EvalJob, raw: str) -> None:
        """Turn the CLI's stderr (our notices, MLflow progress bars, JSON logs) into a phase,
        progress and a readable log tail."""
        for line in raw.replace("\r", "\n").splitlines():
            text = line.strip()
            if not text:
                continue
            match = _PROGRESS.search(text)
            if match and ("%" in text or "it/s" in text or "s/it" in text):
                done, total = int(match.group(1)), int(match.group(2))
                if 0 < total <= 10000:
                    job.progress = (done, total)
                    job.phase = f"scoring cases ({done}/{total})"
                continue  # progress bars update in place: not logged
            if text.startswith("evaluating "):
                job.phase = "running the prompt on the golden set" + ("" if job.judges is False else " and judging")
            elif text.startswith("{") and '"message"' in text:
                try:
                    message = json.loads(text).get("message", "")
                except ValueError:
                    message = ""
                if message:
                    text = message
                    if "recorded" in message or "dataset" in message:
                        job.phase = "recording results (MLflow, Unity Catalog)"
            if not _NOISE.search(text):
                job.log.append(text[:400])

    def _finish(self, job: EvalJob, code: int, stdout: str) -> None:
        result = None
        start = stdout.find("{")
        if start >= 0:
            try:
                result = json.loads(stdout[start:])
            except ValueError:
                result = None
        candidate = (result or {}).get("candidate") or {}
        if candidate.get("run_id"):
            job.run_id = candidate["run_id"]
            job.verdict = candidate.get("verdict")
            job.combined_score = candidate.get("combined_mean")
            job.hard_gate_pass_rate = candidate.get("hard_gate_pass_rate")
            job.cases = len(candidate.get("cases") or [])
            job.status = BLOCKED if job.verdict == "BLOCKED" else FINISHED
            job.phase = f"finished: {job.verdict}"
            return
        job.status = FAILED
        tail = [line for line in list(job.log)[-12:] if line and not line.startswith("(re-run with -v")]
        errors = [line for line in tail if line.lower().startswith("error:") or "Error" in line]
        message = (errors or tail or [f"lighthouse eval exited with code {code}"])[-1]
        job.error = job.error or (message[6:].strip() if message.lower().startswith("error:") else message)
        job.phase = "failed"
