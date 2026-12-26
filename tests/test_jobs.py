"""Core jobs module (spec-async-jobs Q2, QD-3 to QD-6) on the in-memory adapters; Postgres: test_postgres_jobs.py.

Enqueue is atomic; the same request twice returns the first job; fair-use limits hold; another organization's job is
not found; a suspended person's queued job fails with its notice on the worker's re-check.
"""

import logging

import pytest
from pydantic import BaseModel

from lighthouse_poc.access.authorizer import Authorizer, InMemoryBindings
from lighthouse_poc.access.catalog import RoleCatalog
from lighthouse_poc.access.errors import PermissionDenied
from lighthouse_poc.access.model import AccessMode, Binding, Principal, Scope
from lighthouse_poc.api.errors import CATALOG
from lighthouse_poc.config import ConfigurationError, _jobs_config
from lighthouse_poc.jobs import (
    AuthorizerJobAccess,
    FairUse,
    InMemoryJobQueue,
    InMemoryJobStore,
    JobKind,
    JobKindRegistry,
    JobLimitReached,
    JobNotCancellable,
    JobNotFound,
    JobPayloadInvalid,
    JobService,
    JobStatus,
    Requester,
    UnknownJobKind,
)
from lighthouse_poc.jobs.errors import (
    JobAccessChanged,
    JobCancelled,
    JobFailed,
    JobIncomplete,
    JobInterrupted,
    JobKindConflict,
    JobTimedOut,
)
from lighthouse_poc.jobs.queue import JobQueue

ORG_A, ORG_B = "org-a", "org-b"


class EvalRequest(BaseModel):
    use_case: str
    dataset: str
    note: str = ""


EVAL = JobKind(
    "evaluation.run",
    EvalRequest,
    permission="eval.run",
    result_kind="reference",
    dedupe=lambda r: f"{r.use_case}/{r.dataset}",
    resource_type="use_case",
    resource_id=lambda r: r.use_case,
)
FIXED = JobKind("platform.sync", EvalRequest, permission="eval.run", cancellable=False)
MINE = JobKind("platform.mine", EvalRequest, permission="eval.run", dedupe=lambda r: r.use_case, dedupe_per_person=True)
TEXT = JobKind(
    "platform.text",
    EvalRequest,
    permission="eval.run",
    result_view=lambda result: {"rows": len(result.get("rows") or [])},
)
RERUN = JobKind(
    "platform.check", EvalRequest, permission="eval.run", dedupe=lambda r: r.use_case, dedupe_while_open=True
)


def service(**kw) -> JobService:
    return JobService(
        kw.pop("store", InMemoryJobStore()),
        kw.pop("queue", InMemoryJobQueue()),
        JobKindRegistry((EVAL, FIXED, RERUN, MINE, TEXT)),
        logger=logging.getLogger("test.jobs"),
        **kw,
    )


ALICE = Requester("alice", ORG_A)
BOB = Requester("bob", ORG_A)
CAROL_B = Requester("carol", ORG_B)


def req(use_case="uc1", dataset="golden", **kw):
    return {"use_case": use_case, "dataset": dataset, **kw}


# ------------------------------------------------------------------ registry
def test_kinds_validate_their_policy_and_payload():
    with pytest.raises(ValueError, match="<area>.<action>"):
        JobKind("Evaluate", EvalRequest, permission="eval.run")
    with pytest.raises(ValueError, match="result_kind"):
        JobKind("a.b", EvalRequest, permission="eval.run", result_kind="huge")
    with pytest.raises(ValueError, match="per_person"):
        JobKind("a.b", EvalRequest, permission="eval.run", per_person=0)
    registry = JobKindRegistry((EVAL,))
    with pytest.raises(JobKindConflict):
        registry.register(JobKind("evaluation.run", EvalRequest, permission="eval.run"))
    with pytest.raises(UnknownJobKind):
        registry.get("nothing.here")
    with pytest.raises(JobPayloadInvalid, match="dataset"):
        EVAL.validate({"use_case": "uc1"})


# ------------------------------------------------------------------ enqueue
def test_enqueue_writes_the_row_the_queue_entry_and_an_event():
    queue = InMemoryJobQueue()
    jobs = service(queue=queue)
    done = jobs.enqueue(ALICE, "evaluation.run", req())
    job = done.job
    assert done.created and job.status is JobStatus.QUEUED and job.queue_job_id == queue.entries[0].queue_job_id
    assert (job.org_id, job.principal_id, job.resource_type, job.resource_id) == (ORG_A, "alice", "use_case", "uc1")
    assert queue.entries[0].job_id == job.job_id and b'"use_case": "uc1"' in queue.entries[0].payload
    assert [e.kind for e in jobs.events(ALICE, job.job_id)] == ["queued"]


def test_enqueue_is_atomic_a_failing_queue_leaves_no_job():
    class Broken(JobQueue):
        def enqueue(self, tx, entrypoint, payload, *, job_id, priority=0):
            raise ConnectionError("queue down")

    store = InMemoryJobStore()
    jobs = service(store=store, queue=Broken())
    with pytest.raises(ConnectionError):
        jobs.enqueue(ALICE, "evaluation.run", req())
    assert store.jobs == {} and store.events == {}
    assert jobs.list(ALICE).total == 0


def test_a_rolled_back_transaction_drops_the_in_memory_queue_entry():
    store, queue = InMemoryJobStore(), InMemoryJobQueue()
    with pytest.raises(RuntimeError):
        with store.transaction() as tx:
            queue.enqueue(tx, "evaluation.run", b"{}", job_id="j1")
            raise RuntimeError("later step failed")
    assert queue.entries == []


def test_the_same_request_twice_returns_the_first_job():
    queue = InMemoryJobQueue()
    jobs = service(queue=queue)
    first = jobs.enqueue(ALICE, "evaluation.run", req())
    again = jobs.enqueue(BOB, "evaluation.run", req(note="double click"))
    assert again.job.job_id == first.job.job_id and not again.created and len(queue.entries) == 1
    other = jobs.enqueue(ALICE, "evaluation.run", req(dataset="other"))
    assert other.created


def test_dedupe_keys_are_per_organization():
    jobs = service()
    a = jobs.enqueue(ALICE, "evaluation.run", req())
    b = jobs.enqueue(CAROL_B, "evaluation.run", req())
    assert b.created and b.job.job_id != a.job.job_id


def test_a_succeeded_job_still_answers_but_a_failed_or_cancelled_one_lets_the_request_start_again():
    jobs = service()
    first = jobs.enqueue(ALICE, "evaluation.run", req()).job
    jobs.start(first.job_id)
    jobs.succeed(first.job_id, result_ref="run-1")
    assert jobs.enqueue(ALICE, "evaluation.run", req()).job.job_id == first.job_id
    failed = jobs.enqueue(ALICE, "evaluation.run", req(dataset="d2")).job
    jobs.fail(failed.job_id)
    retry = jobs.enqueue(ALICE, "evaluation.run", req(dataset="d2"))
    assert retry.created and retry.job.job_id != failed.job_id
    jobs.cancel(ALICE, retry.job.job_id)
    assert jobs.enqueue(ALICE, "evaluation.run", req(dataset="d2")).created


def test_a_kind_deduped_only_while_open_starts_again_after_it_succeeded():
    """Q6: an evaluation or a check asked again after it ended is new work; twice while it waits or runs is one job."""
    jobs = service()
    first = jobs.enqueue(ALICE, "platform.check", req()).job
    assert jobs.enqueue(ALICE, "platform.check", req()).job.job_id == first.job_id
    jobs.start(first.job_id)
    assert jobs.enqueue(ALICE, "platform.check", req()).job.job_id == first.job_id
    done = jobs.succeed(first.job_id, result={"ok": True})
    assert done.dedupe_key is None and done.result == {"ok": True}
    again = jobs.enqueue(ALICE, "platform.check", req())
    assert again.created and again.job.job_id != first.job_id


def test_kinds_without_a_dedupe_rule_start_a_job_each_time():
    jobs = service()
    assert jobs.enqueue(ALICE, "platform.sync", req()).created
    assert jobs.enqueue(ALICE, "platform.sync", req()).created


# ------------------------------------------------------------------ fair use
def test_a_person_may_have_only_so_many_jobs_waiting():
    jobs = service(fair_use=FairUse(queued_per_person=2))
    for n in range(2):
        jobs.enqueue(ALICE, "evaluation.run", req(dataset=f"d{n}"))
    with pytest.raises(JobLimitReached):
        jobs.enqueue(ALICE, "evaluation.run", req(dataset="d9"))
    assert jobs.enqueue(BOB, "evaluation.run", req(dataset="d9")).created  # someone else is not held up


def test_admission_holds_back_beyond_the_running_limits_and_says_how_many_wait():
    jobs = service(fair_use=FairUse(per_person=1, per_org=2))
    a1, a2 = (jobs.enqueue(ALICE, "evaluation.run", req(dataset=f"a{n}")).job for n in range(2))
    b1, b2 = (jobs.enqueue(BOB, "evaluation.run", req(dataset=f"b{n}")).job for n in range(2))
    assert jobs.admission(a1).start
    jobs.start(a1.job_id)
    held = jobs.admission(a2)
    assert not held.start and held.reason == "per_person" and held.ahead == 0  # a1 runs; nothing queued before a2
    jobs.start(b1.job_id)
    assert jobs.admission(b2).reason == "per_person"
    c1 = jobs.enqueue(Requester("carol", ORG_A), "evaluation.run", req(dataset="c")).job
    org_held = jobs.admission(c1)  # alice and bob run one each: the organization's two
    assert not org_held.start and org_held.reason == "per_org" and org_held.ahead == 2  # a2 and b2 wait before it
    assert jobs.ahead(jobs.get(BOB, b2.job_id)) == 1
    other_org = jobs.enqueue(CAROL_B, "evaluation.run", req()).job
    assert jobs.admission(other_org).start  # another organization has its own share
    jobs.succeed(a1.job_id)
    assert jobs.admission(a2).start and jobs.admission(c1).start


def test_a_kind_or_the_profile_sets_its_own_running_limits():
    assert FairUse().limits(EVAL) == (2, 8)
    assert FairUse().limits(JobKind("a.b", EvalRequest, permission="eval.run", per_person=1, per_org=3)) == (1, 3)
    assert FairUse(kinds={"evaluation.run": {"per_person": 4}}).limits(EVAL) == (4, 8)


# ------------------------------------------------------------------ seeing and cancelling
def test_people_see_their_own_jobs_and_another_organizations_job_is_not_found():
    jobs = service()
    mine = jobs.enqueue(ALICE, "evaluation.run", req()).job
    jobs.enqueue(BOB, "evaluation.run", req(dataset="b"))
    theirs = jobs.enqueue(CAROL_B, "evaluation.run", req()).job
    assert jobs.get(ALICE, mine.job_id).job_id == mine.job_id
    with pytest.raises(JobNotFound):
        jobs.get(ALICE, theirs.job_id)
    with pytest.raises(JobNotFound):
        jobs.cancel(ALICE, theirs.job_id)
    with pytest.raises(JobNotFound):
        jobs.get(ALICE, "no-such-job")


def test_the_list_pages_on_the_server_newest_first_with_filters():
    jobs = service()
    ids = [jobs.enqueue(ALICE, "platform.sync", req(dataset=str(n))).job.job_id for n in range(12)]
    page = jobs.list(ALICE, limit=10)
    assert (page.total, len(page.items), page.items[0].job_id) == (12, 10, ids[-1])
    assert [j.job_id for j in jobs.list(ALICE, limit=10, offset=10).items] == [ids[1], ids[0]]
    assert jobs.list(ALICE, limit=7).limit == 10  # only 10, 25, 50, 100
    jobs.cancel(ALICE, ids[0])
    assert jobs.list(ALICE, statuses=[JobStatus.CANCELLED]).total == 1
    assert jobs.list(ALICE, kind="evaluation.run").total == 0
    assert jobs.list(CAROL_B).total == 0  # another organization's: none


def test_cancel_stops_a_queued_job_and_asks_a_running_one_to_stop():
    jobs = service()
    queued = jobs.enqueue(ALICE, "evaluation.run", req()).job
    cancelled = jobs.cancel(ALICE, queued.job_id)
    assert cancelled.status is JobStatus.CANCELLED and cancelled.notice_code == "job_cancelled"
    assert jobs.start(queued.job_id).status is JobStatus.CANCELLED  # the worker leaves it alone
    running = jobs.enqueue(ALICE, "evaluation.run", req(dataset="d2")).job
    jobs.start(running.job_id)
    asked = jobs.cancel(ALICE, running.job_id)
    assert asked.status is JobStatus.RUNNING and asked.cancel_requested
    assert jobs.fail(running.job_id, cancelled=True).status is JobStatus.CANCELLED
    with pytest.raises(JobNotCancellable):
        jobs.cancel(ALICE, running.job_id)
    fixed = jobs.enqueue(ALICE, "platform.sync", req()).job
    jobs.start(fixed.job_id)
    with pytest.raises(JobNotCancellable):
        jobs.cancel(ALICE, fixed.job_id)
    events = [e.kind for e in jobs.events(ALICE, running.job_id)]
    assert events == ["queued", "started", "cancel_requested", "cancelled"]


def test_progress_is_kept_within_zero_and_one_and_success_records_the_result():
    jobs = service()
    job = jobs.enqueue(ALICE, "evaluation.run", req()).job
    jobs.start(job.job_id)
    assert jobs.progress(job.job_id, 1.7, "12 of 12 records").progress == 1.0
    done = jobs.succeed(job.job_id, result={"cases": 12}, result_ref="run-9")
    assert (done.status, done.result, done.result_ref, done.attempts) == (
        JobStatus.SUCCEEDED,
        {"cases": 12},
        "run-9",
        1,
    )
    assert done.as_dict()["status"] == "succeeded" and "dedupe_key" not in done.as_dict()


# ------------------------------------------------------------------ access (ADR-028 through AuthorizerJobAccess)
class Directory:
    def __init__(self):
        self.people = {p: Principal(p) for p in ("alice", "bob", "admin", "viewer")}
        self.orgs = {ORG_A: True, ORG_B: True}

    def suspend(self, pid):
        self.people[pid] = Principal(pid, active=False, status="suspended")


def access_service(mode=AccessMode.ENFORCE):
    directory = Directory()
    bindings = InMemoryBindings(
        [
            Binding("alice", "developer", Scope.org(ORG_A)),
            Binding("bob", "developer", Scope.org(ORG_A)),
            Binding("admin", "org_admin", Scope.org(ORG_A)),
            Binding("viewer", "viewer", Scope.org(ORG_A)),
        ]
    )
    catalog = RoleCatalog.load()
    access = AuthorizerJobAccess(
        Authorizer(catalog, bindings, mode), directory.people.get, lambda org: directory.orgs.get(org, True)
    )
    return service(access=access), directory


def test_access_runs_through_the_role_catalogue():
    jobs, _ = access_service()
    alices = jobs.enqueue(ALICE, "evaluation.run", req()).job
    with pytest.raises(PermissionDenied):  # a viewer runs nothing
        jobs.enqueue(Requester("viewer", ORG_A), "evaluation.run", req(dataset="v"))
    with pytest.raises(JobNotFound):  # bob sees his own jobs only
        jobs.get(BOB, alices.job_id)
    admin = Requester("admin", ORG_A)
    assert jobs.get(admin, alices.job_id).job_id == alices.job_id  # job.view.all
    assert jobs.list(admin).total == 1 and jobs.list(Requester("viewer", ORG_A)).total == 0
    assert jobs.cancel(admin, alices.job_id).status is JobStatus.CANCELLED  # job.cancel on anyone's job


def test_a_developer_cancels_only_their_own_job():
    jobs, _ = access_service()
    alices = jobs.enqueue(ALICE, "evaluation.run", req()).job
    assert jobs.cancel(ALICE, alices.job_id).status is JobStatus.CANCELLED  # job.cancel:own


def test_a_suspended_persons_queued_job_fails_with_its_notice_on_the_recheck():
    jobs, directory = access_service()
    job = jobs.enqueue(ALICE, "evaluation.run", req()).job
    assert jobs.recheck(job.job_id).status is JobStatus.QUEUED  # still allowed: unchanged
    directory.suspend("alice")
    refused = jobs.recheck(job.job_id)
    assert (refused.status, refused.notice_code) == (JobStatus.FAILED, "job_access_changed")
    assert jobs.start(job.job_id).status is JobStatus.FAILED  # never started afterwards


def test_a_suspended_organization_stops_its_queued_jobs_too():
    jobs, directory = access_service()
    job = jobs.enqueue(ALICE, "evaluation.run", req()).job
    directory.orgs[ORG_A] = False
    assert jobs.recheck(job.job_id).notice_code == "job_access_changed"


def test_audit_mode_records_but_never_blocks():
    jobs, directory = access_service(AccessMode.AUDIT)
    job = jobs.enqueue(Requester("viewer", ORG_A), "evaluation.run", req()).job
    directory.suspend("viewer")
    assert jobs.recheck(job.job_id).status is JobStatus.QUEUED


# ------------------------------------------------------------------ notices and profile
@pytest.mark.parametrize(
    "exc, code, status",
    [
        (JobNotFound("t-404"), "job_not_found", 404),
        (JobLimitReached("t-429"), "job_limit_reached", 429),
        (JobNotCancellable("t-409"), "job_not_cancellable", 409),
        (JobPayloadInvalid("t-422"), "job_payload_invalid", 422),
        (JobAccessChanged("t-403"), "job_access_changed", 403),
        (JobFailed("t-500"), "job_failed", 500),
        (JobCancelled("t-409c"), "job_cancelled", 409),
        (JobTimedOut("t-504"), "job_timed_out", 504),
        (JobInterrupted("t-500i"), "job_interrupted", 500),
        (JobIncomplete("t-500p"), "job_incomplete", 500),
    ],
)
def test_every_job_failure_has_a_notice(exc, code, status):
    err = CATALOG.classify(exc)
    assert (err.code, err.status) == (code, status)
    assert str(exc) not in err.message


def test_the_profile_section_sets_fair_use_and_refuses_nonsense():
    assert _jobs_config(None, "p").per_person == 2
    config = _jobs_config({"per_person": 3, "queued_per_person": "5", "kinds": {"evaluation.run": {"per_org": 4}}}, "p")
    assert (config.per_person, config.per_org, config.queued_per_person) == (3, 8, 5)
    assert dict(config.kinds) == {"evaluation.run": {"per_org": 4}}
    for bad in ({"per_person": 0}, {"per_org": "many"}, {"kinds": {"a.b": {"timeout": 3}}}, ["x"]):
        with pytest.raises(ConfigurationError):
            _jobs_config(bad, "p")


def test_a_finished_job_is_never_overwritten_and_an_unknown_one_is_not_found():
    """Review of #175: transitions apply only from the states they are allowed from."""
    jobs = service()
    cancelled = jobs.enqueue(ALICE, "evaluation.run", req()).job
    jobs.cancel(ALICE, cancelled.job_id)
    assert jobs.succeed(cancelled.job_id, result={"cases": 1}).status is JobStatus.CANCELLED
    assert jobs.progress(cancelled.job_id, 0.5).progress is None
    assert jobs.fail(cancelled.job_id).status is JobStatus.CANCELLED
    done = jobs.enqueue(ALICE, "evaluation.run", req(dataset="d2")).job
    jobs.start(done.job_id)
    jobs.succeed(done.job_id, result={"first": True})
    rerun = jobs.succeed(done.job_id, result={"first": False})  # a re-run after a worker crash
    assert rerun.result == {"first": True}
    assert jobs.fail(done.job_id).status is JobStatus.SUCCEEDED
    queued = jobs.enqueue(ALICE, "evaluation.run", req(dataset="d3")).job
    assert jobs.succeed(queued.job_id).status is JobStatus.QUEUED  # never succeeds without running
    assert jobs.fail(queued.job_id).status is JobStatus.FAILED  # a queued job may fail
    assert [e.kind for e in jobs.events(ALICE, done.job_id)] == ["queued", "started", "succeeded"]
    for call in (lambda: jobs.progress("nope", 0.1), lambda: jobs.succeed("nope"), lambda: jobs.fail("nope")):
        with pytest.raises(JobNotFound):
            call()


def test_a_kind_deduped_per_person_gives_a_colleague_their_own_job():
    """Q6 review: a developer sees only their own jobs, so a colleague's identical evaluation must be one they can
    follow; the same person asking twice is still one job."""
    jobs, _ = access_service()
    alices = jobs.enqueue(ALICE, "platform.mine", req()).job
    assert jobs.enqueue(ALICE, "platform.mine", req()).job.job_id == alices.job_id
    bobs = jobs.enqueue(BOB, "platform.mine", req())
    assert bobs.created and bobs.job.job_id != alices.job_id
    assert jobs.get(BOB, bobs.job.job_id).job_id == bobs.job.job_id  # he can open and follow it
    # the default stays per organization (an import done once for everyone)
    shared = jobs.enqueue(ALICE, "evaluation.run", req(dataset="s")).job
    assert jobs.enqueue(BOB, "evaluation.run", req(dataset="s")).job.job_id == shared.job_id


def test_a_result_view_replaces_the_result_everywhere_it_leaves_the_service():
    """Q6 review: a traces result holds text that is served only with the prompt's own check; lists, details and the
    live feed carry a summary, also for the person who started the job."""
    jobs = service()
    job = jobs.enqueue(ALICE, "platform.text", req()).job
    jobs.start(job.job_id)
    jobs.succeed(job.job_id, result={"rows": ["the request text", "the response text"]})
    assert jobs.get(ALICE, job.job_id).result == {"rows": 2}
    assert jobs.list(ALICE).items[0].result == {"rows": 2}
    assert jobs.peek(job.job_id).result == {"rows": ["the request text", "the response text"]}  # kept for its route


def test_a_job_of_a_kind_unknown_here_shows_no_result():
    """Q6 review: nothing in this process says who may read it (a kind registered only in the worker)."""
    store = InMemoryJobStore()
    full = service(store=store)
    job = full.enqueue(ALICE, "platform.text", req()).job
    full.start(job.job_id)
    full.succeed(job.job_id, result={"rows": ["text"]})
    partial = JobService(store, InMemoryJobQueue(), JobKindRegistry((EVAL,)), logger=logging.getLogger("t"))
    assert full.get(ALICE, job.job_id).result == {"rows": 1}
    assert partial.get(ALICE, job.job_id).result is None


def test_several_jobs_are_queued_together_or_not_at_all():
    """X-87: one transaction for the whole set, so a waiting limit leaves nothing behind."""
    queue = InMemoryJobQueue()
    jobs = service(queue=queue, fair_use=FairUse(queued_per_person=2))
    with pytest.raises(JobLimitReached):
        jobs.enqueue_all(ALICE, "evaluation.run", [req(dataset=f"d{n}") for n in range(3)])
    assert queue.entries == [] and jobs.open_jobs("evaluation.run") == []
    both = jobs.enqueue_all(ALICE, "evaluation.run", [req(dataset="d0"), req(dataset="d0")])
    assert [e.created for e in both] == [True, False] and both[0].job.job_id == both[1].job.job_id
    assert len(queue.entries) == 1


def test_room_counts_what_waits_and_states_reads_jobs_whoever_started_them():
    """MM3: an upgrade checks the room before it queues two jobs per prompt, and reads its jobs, which a colleague started."""
    jobs = service(fair_use=FairUse(queued_per_person=4))
    assert jobs.room(ALICE, "evaluation.run") == (0, 4)
    first = jobs.enqueue(ALICE, "evaluation.run", req(dataset="a")).job
    second = jobs.enqueue(ALICE, "evaluation.run", req(dataset="b")).job
    assert jobs.room(ALICE, "evaluation.run") == (2, 4) and jobs.room(BOB, "evaluation.run") == (0, 4)
    states = jobs.states([first.job_id, second.job_id, "nobody-knows-it", ""])
    assert set(states) == {first.job_id, second.job_id}  # an ID that is not found is left out
    assert states[first.job_id].principal_id == "alice"  # no viewer check: the caller has checked the organization


def test_a_job_started_for_a_group_is_stopped_by_someone_else_and_one_that_ended_is_left_alone():
    jobs = service()
    queued = jobs.enqueue(ALICE, "evaluation.run", req(dataset="a")).job
    stopped = jobs.stop_started_for(queued.job_id)
    assert stopped is not None and stopped.status.value == "cancelled"
    assert jobs.stop_started_for(queued.job_id) is None  # already ended
    assert jobs.stop_started_for("no-such-job") is None
    assert jobs.get(ALICE, queued.job_id).status.value == "cancelled"


# ------------------------------------------------------------------ a job of the system (PF12 review, S5)
def test_a_system_job_belongs_to_nobody_checks_nobody_and_is_in_no_ones_activity():
    class Nobody(Exception):
        pass

    class Refuses:
        def require(self, requester, permission, **kw):
            raise Nobody(permission)

        def allows(self, requester, permission, **kw):
            return False

    check = JobKind(
        "platform.system_check",
        EvalRequest,
        permission="eval.run",
        system=True,
        dedupe=lambda r: "all",
        dedupe_while_open=True,
    )
    queue = InMemoryJobQueue()
    jobs = JobService(
        InMemoryJobStore(),
        queue,
        JobKindRegistry((check, FIXED)),
        logger=logging.getLogger("test.jobs"),
        access=Refuses(),
    )
    first = jobs.enqueue_system("platform.system_check", req())
    assert first.created and (first.job.principal_id, first.job.org_id) == (None, None)
    assert not jobs.enqueue_system("platform.system_check", req()).created  # one waits: the same check
    assert len(queue.entries) == 1
    assert jobs.recheck(first.job.job_id).job_id == first.job.job_id  # no person to ask again
    with pytest.raises(JobPayloadInvalid, match="not a system job"):  # a person's kind is never asked this way
        jobs.enqueue_system("platform.sync", req())
    with pytest.raises(Nobody):  # and a person asking by hand is still checked
        jobs.enqueue(ALICE, "platform.system_check", req())
    open_jobs = JobService(
        jobs.store, InMemoryJobQueue(), JobKindRegistry((check,)), logger=logging.getLogger("test.jobs")
    )
    assert open_jobs.list(ALICE).total == 0 and open_jobs.list(ALICE, mine=True).total == 0
