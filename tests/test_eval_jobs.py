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


def test_the_traces_job_keeps_rows_or_says_why_it_skipped(monkeypatch):
    ctx = SimpleNamespace(job=SimpleNamespace(job_id="j"), progress=lambda *a: None, logger=LOG)
    trace = SimpleNamespace(
        info=SimpleNamespace(trace_id="t", tags={"lighthouse.case_id": "B"}, state="OK", assessments=[]),
        data=SimpleNamespace(request='{"inputs": {"case_id": "B"}}', response='{"ok": true}'),
    )
    monkeypatch.setattr(eval_jobs, "SEARCH", lambda run_id: [trace])
    loaded = eval_jobs.load_traces(ctx, eval_jobs.EvalTraces(run_id="r", prompt_name="lh.p"))
    assert (
        loaded["status"] == "ok"
        and loaded["traces"][0]["case_id"] == "B"
        and loaded["traces"][0]["response"] == {"ok": True}
    )

    def refused(run_id):
        raise PermissionError("no trace access")

    monkeypatch.setattr(eval_jobs, "SEARCH", refused)
    skipped = eval_jobs.load_traces(ctx, eval_jobs.EvalTraces(run_id="r", prompt_name="lh.p"))
    assert skipped == {"status": "skipped", "detail": "traces unavailable (PermissionError)", "traces": []}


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
    monkeypatch.setattr(ops_jobs, "_once", lambda profile, what, build: jobs)
    profile = SimpleNamespace(ops_store=SimpleNamespace(kind="postgres"))
    assert ops_jobs.clear_results_every(profile) == 3600.0
    assert ops_jobs.clear_results_every(SimpleNamespace(ops_store=SimpleNamespace(kind="none"))) == 0.0
    assert ops_jobs.clear_results(profile, LOG) == {"eval.traces": 1}
    assert jobs.peek(old.job_id).result is None and jobs.peek(new.job_id).result["traces"] == ["b"]
