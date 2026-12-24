"""Platform operations as jobs (spec-async-jobs Q10): an approval's evidence is a job the worker records.

The app writes the approval, then enqueues ``release.record`` instead of starting a thread; the worker records the same
evidence with ``approval.record_decision``. Asking twice for one approval gives one job (dedupe on the record ID).
"""

import asyncio
import logging
from dataclasses import asdict
from types import SimpleNamespace

from lighthouse_poc.approval import ApprovalRecord
from lighthouse_poc.config import WorkerConfig, load_profile
from lighthouse_poc.jobs import REGISTRY, InMemoryJobQueue, InMemoryJobStore, JobService, JobStatus, Requester
from lighthouse_poc.platform import ops_jobs
from lighthouse_worker.engines import MemoryEngine
from lighthouse_worker.metrics import WorkerMetrics
from lighthouse_worker.runner import JobRunner

LOG = logging.getLogger("test.ops_jobs")
PROFILE = load_profile("local", env={})


def record(**changes) -> ApprovalRecord:
    fields = {
        name: "x"
        for name in ApprovalRecord.__dataclass_fields__
        if name not in {"checks", "combined_score", "hard_gate_pass_rate"}
    }
    fields.update(
        record_id="rec-1",
        decision="approve",
        prompt_name="lh.claims.intake",
        prompt_version="2",
        run_id="run-9",
        alias=None,
        previous_alias_version=None,
        combined_score=0.9,
        hard_gate_pass_rate=1.0,
        org_id="agenticplatform",
        author_principal_id="author",
        reviewer_principal_id="reviewer",
        self_approved=False,
        checks=[],
    )
    fields.update(changes)
    return ApprovalRecord(**fields)


def service() -> JobService:
    return JobService(InMemoryJobStore(), InMemoryJobQueue(), REGISTRY, logger=LOG)


def drain(jobs: JobService, job_id: str) -> None:
    metrics = WorkerMetrics()
    runner = JobRunner(jobs, REGISTRY, logger=LOG, metrics=metrics, profile=PROFILE, cancel_check=0.05)
    config = WorkerConfig(dequeue_timeout=0.05, heartbeat_timeout=1, idle_stop=0)
    engine = MemoryEngine(jobs.queue, runner, config, metrics, LOG)

    async def go():
        stop = asyncio.Event()
        task = asyncio.create_task(engine.run(stop))
        for _ in range(200):
            if not jobs.peek(job_id).status.open:
                break
            await asyncio.sleep(0.02)
        stop.set()
        await task

    asyncio.run(go())


def test_the_worker_records_an_approvals_evidence(monkeypatch):
    seen = []

    def record_decision(profile, logger, rec, run):
        seen.append((rec.record_id, run.info.run_id))
        return {"human_review": {"status": "recorded"}, "platform_records": {"status": "skipped"}}

    monkeypatch.setattr("lighthouse_poc.approval.record_decision", record_decision)

    class Client:
        def get_run(self, run_id):
            return SimpleNamespace(info=SimpleNamespace(run_id=run_id, experiment_id="7"))

    monkeypatch.setattr("mlflow.MlflowClient", Client)
    jobs = service()
    job = jobs.enqueue(Requester("reviewer", "agenticplatform"), "release.record", {"record": asdict(record())}).job
    assert (job.resource_type, job.resource_id) == ("prompt", "lh.claims.intake")
    drain(jobs, job.job_id)
    done = jobs.peek(job.job_id)
    assert done.status is JobStatus.SUCCEEDED, done.notice_code
    assert done.result == {"human_review": "recorded", "platform_records": "skipped"}
    assert seen == [("rec-1", "run-9")]


def test_one_approval_gives_one_recording_job():
    jobs = service()
    who = Requester("reviewer", "agenticplatform")
    first = jobs.enqueue(who, "release.record", {"record": asdict(record())})
    again = jobs.enqueue(who, "release.record", {"record": asdict(record())})
    assert first.created and not again.created and again.job.job_id == first.job.job_id


def test_the_app_enqueues_the_evidence_as_the_reviewer_instead_of_a_thread():
    from lighthouse_poc.api.services import AppServices
    from lighthouse_poc.api.settings import AppSettings
    from lighthouse_poc.sessions.store import SqliteSessionStore

    services = AppServices(
        PROFILE, AppSettings(session_store="sqlite", sqlite_path=":memory:"), SqliteSessionStore(":memory:"), LOG
    )
    services._job_service = service()
    job_id = services._enqueue_release(record(record_id="rec-2"))
    job = services.job_service.peek(job_id)
    assert (job.kind, job.principal_id, job.org_id, job.status) == (
        "release.record",
        "reviewer",
        "agenticplatform",
        JobStatus.QUEUED,
    )


def test_the_platform_operations_are_job_kinds_with_their_permissions():
    kinds = {
        k.name: k for k in REGISTRY.all() if k.name in {"platform.doctor", "platform.gateway_check", "release.record"}
    }
    assert {n: k.permission for n, k in kinds.items()} == {
        "platform.doctor": "doctor.run",
        "platform.gateway_check": "org.settings.manage",
        "release.record": "prompt.version.approve",
    }
    assert all(k.handler is not None for k in kinds.values())
    assert ops_jobs.GATEWAY_CHECK_JOB.concurrency_limit == 1  # one gateway check at a time across workers
    assert ops_jobs.RELEASE_RECORD.recheck is False and ops_jobs.RELEASE_RECORD.retries == 2
    assert ops_jobs.DOCTOR.recheck and ops_jobs.GATEWAY_CHECK_JOB.recheck  # only the evidence skips the second check
    assert (ops_jobs.DOCTOR.result_permission, ops_jobs.GATEWAY_CHECK_JOB.result_permission) == (
        "doctor.run",
        "org.settings.manage",
    )


class _ChangingAccess:
    """Allows at enqueue; refuses from then on, as if the reviewer was suspended before the worker started."""

    def __init__(self):
        self.refuse = False

    def require(self, requester, permission, *, owner_id=None, job_id=None):
        if self.refuse:
            raise PermissionError(permission)

    def allows(self, requester, permission, *, owner_id=None, job_id=None):
        return not self.refuse


def test_the_evidence_is_recorded_even_when_the_reviewer_loses_access_before_the_worker_starts(monkeypatch):
    seen = []
    monkeypatch.setattr(
        "lighthouse_poc.approval.record_decision",
        lambda profile, logger, rec, run: seen.append(rec.record_id) or {"human_review": {"status": "recorded"}},
    )

    class Client:
        def get_run(self, run_id):
            return SimpleNamespace(info=SimpleNamespace(run_id=run_id, experiment_id="7"))

    monkeypatch.setattr("mlflow.MlflowClient", Client)
    access = _ChangingAccess()
    jobs = JobService(InMemoryJobStore(), InMemoryJobQueue(), REGISTRY, access=access, logger=LOG)
    job = jobs.enqueue(Requester("reviewer", "agenticplatform"), "release.record", {"record": asdict(record())}).job
    access.refuse = True  # suspended, role removed or moved between the approval and the worker
    drain(jobs, job.job_id)
    done = jobs.peek(job.job_id)
    assert done.status is JobStatus.SUCCEEDED, done.notice_code
    assert seen == ["rec-1"] and done.principal_id == "reviewer"  # still shown as the reviewer's in Activity


def test_a_kind_that_checks_again_is_still_refused_when_the_person_lost_access():
    access = _ChangingAccess()
    jobs = JobService(InMemoryJobStore(), InMemoryJobQueue(), REGISTRY, access=access, logger=LOG)
    job = jobs.enqueue(Requester("admin", "agenticplatform"), "platform.gateway_check", {}).job
    access.refuse = True
    assert jobs.recheck(job.job_id).notice_code == "job_access_changed"


def _registry_service(evidence, recorder):
    from lighthouse_poc.prompt_service import PromptRegistryService

    return PromptRegistryService(PROFILE, LOG, recorder=recorder, evidence=evidence)


def test_an_approval_whose_evidence_cannot_be_queued_records_it_in_the_app(caplog):
    def no_queue(rec):
        raise ConnectionError("operational store unreachable")

    recorded = []

    def recorder(profile, logger, rec, run):
        recorded.append(rec.record_id)
        return {"human_review": {"status": "recorded"}}

    with caplog.at_level(logging.WARNING, logger=LOG.name):
        result = _registry_service(no_queue, recorder)._record_evidence(record(), run=None)
    assert result == {"recording": {"human_review": {"status": "recorded"}}, "evidence_job": None}
    assert recorded == ["rec-1"]
    (line,) = [r for r in caplog.records if r.getMessage() == "release_evidence_not_queued"]
    assert line.error_type == "ConnectionError"


def test_an_approval_never_fails_after_it_was_written_even_when_the_evidence_fails_twice():
    def no_queue(rec):
        raise RuntimeError("waiting limit")

    def recorder(profile, logger, rec, run):
        raise TimeoutError("trace search")

    result = _registry_service(no_queue, recorder)._record_evidence(record(), run=None)
    assert result == {"recording": {"error": {"status": "failed", "detail": "TimeoutError"}}, "evidence_job": None}


def test_a_queued_evidence_job_is_named_in_the_response():
    result = _registry_service(lambda rec: "job-7", recorder=None)._record_evidence(record(), run=None)
    assert result == {"recording": "queued", "evidence_job": "job-7"}


def test_what_a_round_needs_is_built_again_for_a_new_profile_and_the_old_entry_is_dropped(monkeypatch):
    monkeypatch.setattr(ops_jobs, "_built", {})
    builds = []

    def build():
        builds.append(1)
        return object()

    first, second = SimpleNamespace(), SimpleNamespace()
    a = ops_jobs.once_per_profile(first, "gateway", build)
    assert ops_jobs.once_per_profile(first, "gateway", build) is a and len(builds) == 1  # kept for the same profile
    b = ops_jobs.once_per_profile(second, "gateway", build)  # the app saved new settings: a new profile object
    assert b is not a and len(builds) == 2
    assert list(ops_jobs._built) == ["gateway"] and ops_jobs._built["gateway"][0] is second  # the old one is gone


class _Roles:
    """Permissions per person: the org admin may run the doctor; the auditor may see every job, not run it."""

    HELD = {
        "admin": {"doctor.run", "job.view", "job.view.all"},
        "auditor": {"job.view", "job.view.all"},
    }

    def require(self, requester, permission, *, owner_id=None, job_id=None):
        if not self.allows(requester, permission):
            raise PermissionError(permission)

    def allows(self, requester, permission, *, owner_id=None, job_id=None):
        return permission in self.HELD.get(requester.principal_id, set())


def test_an_auditor_sees_that_the_doctor_ran_but_not_what_it_found():
    jobs = JobService(InMemoryJobStore(), InMemoryJobQueue(), REGISTRY, access=_Roles(), logger=LOG)
    admin, auditor = Requester("admin", "agenticplatform"), Requester("auditor", "agenticplatform")
    job = jobs.enqueue(admin, "platform.doctor", {}).job
    findings = {"user": "the app's service principal", "findings": [{"check": "warehouse", "status": "MISSING"}]}
    with jobs.store.transaction() as tx:
        tx.update(job.job_id, status=JobStatus.SUCCEEDED, result=findings)
    assert jobs.get(admin, job.job_id).result == findings  # the person who ran it
    seen = jobs.get(auditor, job.job_id)
    assert seen.status is JobStatus.SUCCEEDED and seen.result is None  # that it ran and how it ended, not what it found
    (listed,) = jobs.list(auditor).items
    assert listed.job_id == job.job_id and listed.result is None


def test_a_result_without_a_result_permission_is_shown_to_everyone_who_sees_the_job(monkeypatch):
    seen_by = {"auditor": {"job.view", "job.view.all"}, "reviewer": {"prompt.version.approve", "job.view"}}
    monkeypatch.setattr(_Roles, "HELD", seen_by)
    jobs = JobService(InMemoryJobStore(), InMemoryJobQueue(), REGISTRY, access=_Roles(), logger=LOG)
    job = jobs.enqueue(Requester("reviewer", "agenticplatform"), "release.record", {"record": asdict(record())}).job
    with jobs.store.transaction() as tx:
        tx.update(job.job_id, status=JobStatus.SUCCEEDED, result={"human_review": "recorded"})
    assert jobs.get(Requester("auditor", "agenticplatform"), job.job_id).result == {"human_review": "recorded"}


def _evidence_job(monkeypatch, recording):
    monkeypatch.setattr("lighthouse_poc.approval.record_decision", lambda profile, logger, rec, run: recording)

    class Client:
        def get_run(self, run_id):
            return SimpleNamespace(info=SimpleNamespace(run_id=run_id, experiment_id="7"))

    monkeypatch.setattr("mlflow.MlflowClient", Client)
    jobs = service()
    job = jobs.enqueue(Requester("reviewer", "agenticplatform"), "release.record", {"record": asdict(record())}).job
    drain(jobs, job.job_id)
    return jobs.peek(job.job_id)


def test_evidence_with_a_part_not_written_ends_incomplete_once_and_says_which_part(monkeypatch, caplog):
    recording = {"human_review": {"status": "done"}, "platform_records": {"status": "failed", "detail": "x"}}
    with caplog.at_level(logging.INFO, logger=LOG.name):
        done = _evidence_job(monkeypatch, recording)
    assert (done.status, done.notice_code, done.attempts) == (JobStatus.FAILED, "job_incomplete", 1)  # never again
    (line,) = [r for r in caplog.records if r.getMessage() == "release_decision_recording_incomplete"]
    assert line.failed == ["platform_records"] and line.recording == {
        "human_review": "done",
        "platform_records": "failed",
    }


def test_recorded_evidence_is_logged_as_the_inline_path_logs_it(monkeypatch, caplog):
    recording = {"human_review": {"status": "done"}, "platform_records": {"status": "skipped"}}
    with caplog.at_level(logging.INFO, logger=LOG.name):
        done = _evidence_job(monkeypatch, recording)
    assert done.status is JobStatus.SUCCEEDED
    (line,) = [r for r in caplog.records if r.getMessage() == "release_decision_recorded"]
    assert line.prompt_name == "lh.claims.intake" and line.job_id == done.job_id
    assert "rationale" not in line.__dict__  # statuses only, never the text


def test_a_release_decision_row_that_could_not_be_written_is_failed_not_skipped(monkeypatch):
    from lighthouse_poc import approval
    from lighthouse_poc.platform import usage_recorder
    from lighthouse_poc.platform.usage_recorder import FlushResult

    class Assets:
        def __init__(self, logger):
            pass

        def human_review(self, *args):
            return SimpleNamespace(as_dict=lambda: {"name": "human_review", "status": "done"})

    monkeypatch.setattr("lighthouse_poc.experiment_assets.ExperimentAssets", Assets)
    monkeypatch.setattr("lighthouse_poc.experiment_assets.run_trace_ids", lambda e, r: ["t1"])
    monkeypatch.setattr(usage_recorder, "should_record", lambda profile: True)
    monkeypatch.setattr(usage_recorder.PlatformWriter, "write", lambda self, rows, what: FlushResult("error", 0, "E"))
    monkeypatch.setattr("lighthouse_poc.platform.eval_records.release_rows", lambda *a: {})
    profile = SimpleNamespace(
        model=lambda key: SimpleNamespace(request_model=lambda: None), platform=SimpleNamespace(use_case="u")
    )
    run = SimpleNamespace(info=SimpleNamespace(experiment_id="7", run_id="run-9"))
    recording = approval.record_decision(profile, LOG, record(), run)
    assert recording["platform_records"]["status"] == "failed"


def test_the_pgq_runner_factory_uses_the_live_profile_and_its_mlflow_servers(monkeypatch):
    import pytest

    from lighthouse_worker import main as worker_main

    profile, calls = object(), []
    monkeypatch.setattr(worker_main, "load_profile", lambda *a: profile)
    monkeypatch.setattr(worker_main, "live_profile", lambda p, log: calls.append(("live", p)) or p)
    monkeypatch.setattr(worker_main, "use_mlflow", lambda p: calls.append(("mlflow", p)))
    monkeypatch.setattr(worker_main, "build_worker", lambda p: SimpleNamespace(engine=object()))  # not PgQueuer
    with pytest.raises(SystemExit):
        asyncio.run(worker_main.factory())
    assert calls == [("live", profile), ("mlflow", profile)]


def test_the_live_feed_hides_the_doctors_findings_from_an_auditor_too():
    from lighthouse_poc.jobs.feed import JobFeed, JobWakeups

    jobs = JobService(InMemoryJobStore(), InMemoryJobQueue(), REGISTRY, access=_Roles(), logger=LOG)
    feed = JobFeed(jobs, JobWakeups(None, LOG), poll=0.05, max_poll=0.2, keepalive=0.5)
    admin, auditor = Requester("admin", "agenticplatform"), Requester("auditor", "agenticplatform")
    findings = {"user": "the app's service principal", "findings": [{"check": "warehouse", "status": "MISSING"}]}

    def run_doctor():
        job = jobs.enqueue(admin, "platform.doctor", {}).job
        with jobs.store.transaction() as tx:
            tx.update(job.job_id, status=JobStatus.SUCCEEDED, result=findings)

    async def go():
        events = feed.events(auditor, timeout=5)
        assert (await anext(events))["type"] == "ready"
        await asyncio.to_thread(run_doctor)
        async for event in events:
            if event["type"] == "job" and event["job"]["status"] == "succeeded":
                await events.aclose()
                return event["job"]
        raise AssertionError("no finished job on the stream")

    shown = asyncio.run(go())
    assert shown["kind"] == "platform.doctor" and shown["result"] is None
