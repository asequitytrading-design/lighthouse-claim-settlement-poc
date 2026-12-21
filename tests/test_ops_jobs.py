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
