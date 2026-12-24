"""Evaluations as background jobs (Q6, spec-async-jobs): the kinds' policy, the CLI's stages as progress, the result
of a run, the follow-up traces job and the hourly clearing of old results. The run through the API (child process,
cancel, notices) is in tests/test_api_registry.py."""

from __future__ import annotations

import logging
from datetime import timedelta
from types import SimpleNamespace

import pytest

from lighthouse_poc import eval_jobs
from lighthouse_poc.jobs import REGISTRY, InMemoryJobQueue, InMemoryJobStore, JobPayloadInvalid, JobService, Requester
from lighthouse_poc.jobs.store import utcnow

LOG = logging.getLogger("test")
ME = Requester("p-dev", "org-a")


def test_one_evaluation_per_person_two_per_organization_and_traces_kept_thirty_days():
    run, traces = REGISTRY.get("eval.run"), REGISTRY.get("eval.traces")
    assert (run.per_person, run.per_org, run.concurrency_limit, run.permission) == (1, 2, 2, "eval.run")
    assert run.label == "Evaluation" and run.result_kind == "reference" and run.cancellable
    assert run.dedupe_while_open and traces.dedupe_while_open  # asked again after it ended: a new run, a fresh load
    assert (
        traces.keep_result_days == 30 and traces.result_permission == "eval.view" and traces.permission == "eval.view"
    )
    request = eval_jobs.EvalRun(prompt_name="lh.p", version="3", model="small")
    assert run.resource(request) == ("prompt_version", "lh.p@3")
    assert run.dedupe_key(request) == run.dedupe_key(eval_jobs.EvalRun(prompt_name="lh.p", version="3", model="small"))
    assert run.dedupe_key(request) != run.dedupe_key(eval_jobs.EvalRun(prompt_name="lh.p", version="3", model="medium"))
    with pytest.raises(JobPayloadInvalid):
        run.validate({"prompt_name": "lh.p", "version": "draft-ab12"})  # drafts are registered first


def test_the_cli_stages_become_progress_never_text_people_wrote():
    stages = eval_jobs.StageReader(judges=True)
    stages.read("evaluating lh.p 3 -> 3 on 4 cases with small + judges ...\n")
    assert stages.stage == "running the prompt on the golden set and judging" and stages.fraction is None
    stages.read("Evaluating:  50%|#####     | 2/4 [00:02, 1.00it/s]\rEvaluating: 100%|##########| 4/4 [00:04]\n")
    assert stages.stage == "scoring cases (4/4)" and stages.fraction == 0.9  # the last tenth is recording
    stages.read('{"message": "eval run recorded in Unity Catalog", "level": "INFO"}\n')
    assert stages.stage == "recording results (MLflow, Unity Catalog)"
    stages.read("error: Could not load prompt version 9 (cause: NOT_FOUND)\n")
    assert stages.last_error.startswith("error: Could not load")  # for the log only


def test_a_run_summary_needs_a_run_id():
    out = 'noise\n{"candidate": {"run_id": "r1", "verdict": "BLOCKED", "combined_mean": 0.4, "cases": [{}, {}]}}'
    assert eval_jobs.run_summary(out) == {
        "run_id": "r1",
        "verdict": "BLOCKED",
        "combined_score": 0.4,
        "hard_gate_pass_rate": None,
        "cases": 2,
    }
    assert eval_jobs.run_summary('{"candidate": {}}') is None and eval_jobs.run_summary("crashed") is None


def _trace(case_id: str):
    return SimpleNamespace(
        info=SimpleNamespace(trace_id="t" + case_id, tags={"lighthouse.case_id": case_id}, state="OK", assessments=[]),
        data=SimpleNamespace(request='{"inputs": {"case_id": "%s"}}' % case_id, response='{"ok": true}'),
    )


def test_the_traces_job_keeps_rows_counts_odd_ones_and_says_whether_every_case_has_one(monkeypatch):
    ctx = SimpleNamespace(job=SimpleNamespace(job_id="j"), progress=lambda *a: None, logger=LOG)
    monkeypatch.setattr(eval_jobs, "SEARCH", lambda run_id: [_trace("B"), _trace("A")])
    loaded = eval_jobs.load_traces(ctx, eval_jobs.EvalTraces(run_id="r", prompt_name="lh.p", cases=2))
    assert loaded["status"] == "ok" and [r["case_id"] for r in loaded["traces"]] == ["A", "B"]
    assert loaded["traces"][0]["response"] == {"ok": True} and loaded["complete"] and loaded["unreadable"] == 0
    # fewer traces than cases (late ones), or none, or one that cannot be read: kept, but not complete
    assert not eval_jobs.load_traces(ctx, eval_jobs.EvalTraces(run_id="r", prompt_name="lh.p", cases=3))["complete"]
    monkeypatch.setattr(eval_jobs, "SEARCH", lambda run_id: [])
    assert not eval_jobs.load_traces(ctx, eval_jobs.EvalTraces(run_id="r", prompt_name="lh.p"))["complete"]
    monkeypatch.setattr(eval_jobs, "SEARCH", lambda run_id: [_trace("A"), SimpleNamespace(info=None, data=None)])
    odd = eval_jobs.load_traces(ctx, eval_jobs.EvalTraces(run_id="r", prompt_name="lh.p", cases=1))
    assert odd["unreadable"] == 1 and len(odd["traces"]) == 1 and not odd["complete"]
    # what lists and the live feed show: counts, never the text
    assert eval_jobs.traces_view(loaded) == {
        "status": "ok",
        "traces": 2,
        "expected": 2,
        "unreadable": 0,
        "complete": True,
    }


def test_a_failed_trace_search_fails_the_job_and_is_retried_never_kept(monkeypatch):
    ctx = SimpleNamespace(job=SimpleNamespace(job_id="j"), progress=lambda *a: None, logger=LOG)

    def refused(run_id):
        raise ConnectionError("trace store did not answer")

    monkeypatch.setattr(eval_jobs, "SEARCH", refused)
    with pytest.raises(eval_jobs.EvalTracesUnavailable) as failed:
        eval_jobs.load_traces(ctx, eval_jobs.EvalTraces(run_id="r", prompt_name="lh.p"))
    assert failed.value.retryable and failed.value.notice_code == "eval_traces_unavailable"
    assert isinstance(failed.value.__cause__, ConnectionError)
    assert REGISTRY.get("eval.traces").retries == 1


# ------------------------------------------------------------------ the child never outlives its job
CHILD = r"""
import os, sys, time
open(sys.argv[1], "w").write(str(os.getpid()))
for i in range(1, 100):
    print(f"Evaluating: {i}/99 [00:01, 1.00it/s]", file=sys.stderr, flush=True)
    time.sleep(0.2)
"""


def _alive(pid: int) -> bool:
    import os

    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    # an exited child not yet reaped is a zombie: gone for our purpose
    import subprocess

    state = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
    return bool(state) and not state.startswith("Z")


def _child_ctx(**kw):
    from lighthouse_poc.jobs.context import JobContext
    from lighthouse_poc.jobs.model import Job

    base = dict(progress=lambda *a: None, cancelled=lambda: False, stopping=lambda: False)
    base.update(kw)
    return JobContext(
        Job(job_id="j", kind="eval.run", payload_version=1, org_id="org-a", principal_id="p-dev"),
        None,
        1,
        base["progress"],
        base["cancelled"],
        profile=SimpleNamespace(name="local"),
        logger=LOG,
        _stopping=base["stopping"],
    )


@pytest.fixture
def child(tmp_path, monkeypatch):
    import sys

    script, pid_file = tmp_path / "child.py", tmp_path / "pid"
    script.write_text(CHILD)
    monkeypatch.setattr(eval_jobs, "COMMAND", lambda profile, request: [sys.executable, str(script), str(pid_file)])
    monkeypatch.setattr(eval_jobs, "PROGRESS_EVERY_S", 0.0)
    monkeypatch.setattr(eval_jobs, "CANCEL_POLL_S", 0.05)
    return lambda: int(pid_file.read_text())


def test_the_child_is_stopped_when_a_progress_write_fails(child):
    """Q6 review: the store went away mid-run; the handler leaves, and so does its child."""

    def store_down(*_):
        raise ConnectionError("store unreachable")

    request = eval_jobs.EvalRun(prompt_name="lh.p", version="1")
    with pytest.raises(ConnectionError):
        eval_jobs.run_evaluation(_child_ctx(progress=lambda f, m=None: f and store_down()), request)
    assert not _alive(child())


def test_a_stopping_worker_stops_the_child_and_hands_the_job_on(child):
    import threading

    from lighthouse_poc.jobs import WorkerStopping

    stop = threading.Event()
    threading.Timer(0.5, stop.set).start()
    with pytest.raises(WorkerStopping):
        eval_jobs.run_evaluation(_child_ctx(stopping=stop.is_set), eval_jobs.EvalRun(prompt_name="lh.p", version="1"))
    assert not _alive(child())


def test_the_child_ends_when_its_worker_is_killed(tmp_path):
    """A killed worker cannot stop its child; the child watches it (``exit_with_parent``) and ends on its own."""
    import subprocess
    import sys
    import time

    pid_file = tmp_path / "pid"
    grandchild = (
        "import os, sys, time; from lighthouse_poc.eval_jobs import exit_with_parent; exit_with_parent(); "
        f"open({str(pid_file)!r}, 'w').write(str(os.getpid())); time.sleep(60)"
    )
    worker = (
        "import os, subprocess, sys, time; "
        f"subprocess.Popen([sys.executable, '-c', {grandchild!r}], env={{**os.environ, "
        f"{eval_jobs.PARENT_ENV!r}: str(os.getpid())}}); time.sleep(60)"
    )
    parent = subprocess.Popen(
        [sys.executable, "-c", worker], env={**__import__("os").environ, "PYTHONPATH": eval_jobs.pythonpath()}
    )
    deadline = time.monotonic() + 15
    while not pid_file.exists() or not pid_file.read_text():
        assert time.monotonic() < deadline, "the child did not start"
        time.sleep(0.05)
    pid = int(pid_file.read_text())
    assert _alive(pid)
    parent.kill()  # SIGKILL: no clean-up runs in the worker
    parent.wait()
    deadline = time.monotonic() + eval_jobs.PARENT_POLL_S * 3
    while _alive(pid) and time.monotonic() < deadline:
        time.sleep(0.1)
    assert not _alive(pid)


def test_old_traces_are_cleared_hourly_where_jobs_are_kept(monkeypatch):
    from lighthouse_poc.platform import ops_jobs

    now = [utcnow() - timedelta(days=31)]
    jobs = JobService(InMemoryJobStore(), InMemoryJobQueue(), REGISTRY, logger=LOG, clock=lambda: now[0])
    old = jobs.enqueue(ME, "eval.traces", {"run_id": "r-old", "prompt_name": "lh.p"}).job
    jobs.claim(old.job_id)
    jobs.succeed(old.job_id, result={"status": "ok", "traces": ["a"]})  # finished 31 days ago
    now[0] = utcnow()
    new = jobs.enqueue(ME, "eval.traces", {"run_id": "r-new", "prompt_name": "lh.p"}).job
    jobs.claim(new.job_id)
    jobs.succeed(new.job_id, result={"status": "ok", "traces": ["b"]})
    monkeypatch.setattr(ops_jobs, "once_per_profile", lambda profile, what, build: jobs)
    profile = SimpleNamespace(ops_store=SimpleNamespace(kind="postgres"))
    assert ops_jobs.clear_results_every(profile) == 3600.0
    assert ops_jobs.clear_results_every(SimpleNamespace(ops_store=SimpleNamespace(kind="none"))) == 0.0
    assert ops_jobs.clear_results(profile, LOG)["eval.traces"] == 1  # other kinds keep results too (Q7)
    assert jobs.peek(old.job_id).result is None and jobs.peek(new.job_id).result["traces"] == ["b"]
