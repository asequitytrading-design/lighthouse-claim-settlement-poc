"""X-68 (ADR-051): background-job limits set by superadmins in the app."""

import logging

import pytest
from pydantic import BaseModel

from lighthouse_poc.jobs import InMemoryJobQueue, InMemoryJobStore, JobKindRegistry, JobService
from lighthouse_poc.jobs.kinds import JobKind
from lighthouse_poc.jobs.service import FairUse
from lighthouse_poc.platform.dialect import DatabricksDialect, PostgresDialect
from lighthouse_poc.platform.job_limits import ALL, Limit, LimitsInvalid, LiveJobLimits, parse_limit

LOG = logging.getLogger("test.job_limits")


class Work(BaseModel):
    n: int = 0


def _kind(name="test.work", **own):
    return JobKind(name, Work, "doctor.run", label="Test work", handler=lambda ctx, p: None, **own)


# ------------------------------------------------------------------ what may be entered
@pytest.mark.parametrize(
    "raw, field",
    [
        ({"per_person": 0}, "per_person"),  # 0 would stop the kind for everybody
        ({"per_org": 1001}, "per_org"),
        ({"queued_per_person": -1}, "queued_per_person"),
        ({"per_person": "two"}, "per_person"),
        ({"per_person": 2.5}, "per_person"),
        ({"per_person": True}, "per_person"),
        ({"max_concurrent": 4}, "max_concurrent"),  # only for every kind: it is the size of a worker
        ({"timeout": 5}, "timeout"),
    ],
)
def test_what_cannot_be_saved_is_named_per_field(raw, field):
    with pytest.raises(LimitsInvalid) as caught:
        parse_limit("test.work", raw)
    assert field in caught.value.fields


def test_empty_values_go_back_to_the_deployments_and_numbers_may_be_text():
    assert parse_limit("test.work", {"per_person": "", "per_org": None}).empty
    assert parse_limit("test.work", {"per_person": "3", "per_org": 40}) == Limit(per_person=3, per_org=40)
    assert parse_limit(ALL, {"max_concurrent": 32}).max_concurrent == 32


# ------------------------------------------------------------------ which value counts
def test_saved_for_the_kind_then_profile_then_code_then_saved_for_all_then_profile_for_all():
    kind, plain = _kind(per_org=50), _kind("test.plain")
    saved: dict = {}
    fair = FairUse(per_person=2, per_org=8, queued_per_person=20, overrides=lambda: saved)
    assert fair.limits(kind) == (2, 50) and fair.limits(plain) == (2, 8) and fair.queued(plain) == 20
    saved[ALL] = {"per_person": 5, "per_org": 30, "queued_per_person": 7}
    assert fair.limits(plain) == (5, 30) and fair.queued(plain) == 7
    assert fair.limits(kind) == (5, 50)  # the kind's own default in code is more specific than "every kind"
    fair = FairUse(per_person=2, per_org=8, kinds={"test.work": {"per_org": 60}}, overrides=lambda: saved)
    assert fair.limits(kind) == (5, 60)  # the profile's value for the kind
    saved["test.work"] = {"per_org": 90, "queued_per_person": 3}
    assert fair.limits(kind) == (5, 90) and fair.queued(kind) == 3  # saved for the kind counts first
    assert fair.limits(_kind("test.work.local.p42")) == (5, 90)  # a process's own variant takes the kind's (Q11)


def test_tables_that_do_not_answer_leave_the_deployments_limits():
    def broken():
        raise ConnectionError("no tables")

    fair = FairUse(per_person=2, per_org=8, overrides=broken)
    assert fair.limits(_kind()) == (2, 8) and fair.queued(_kind()) == 20 and fair.max_concurrent(8) == 8


def test_a_worker_takes_its_size_from_the_row_for_every_kind():
    saved = {ALL: {"max_concurrent": 32}}
    assert FairUse(overrides=lambda: saved).max_concurrent(8) == 32
    assert FairUse().max_concurrent(8) == 8


def test_the_waiting_limit_saved_for_a_kind_holds_at_enqueue():
    from lighthouse_poc.jobs import JobLimitReached, Requester

    kinds = JobKindRegistry()
    kind = kinds.register(_kind())
    saved = {"test.work": {"queued_per_person": 2}}
    service = JobService(InMemoryJobStore(), InMemoryJobQueue(), kinds, fair_use=FairUse(overrides=lambda: saved))
    ann = Requester("ann", "org1")
    service.enqueue(ann, kind.name, {"n": 1})
    service.enqueue(ann, kind.name, {"n": 2})
    with pytest.raises(JobLimitReached):
        service.enqueue(ann, kind.name, {"n": 3})
    saved["test.work"] = {}  # removed in the app: the profile's 20 again, no restart
    service.enqueue(ann, kind.name, {"n": 3})


# ------------------------------------------------------------------ reading and writing the table
class Table:
    def __init__(self):
        self.rows: list[dict] = []
        self.reads = 0

    def query(self, sql):
        self.reads += 1
        return [dict(r) for r in self.rows]


@pytest.mark.parametrize("dialect", [PostgresDialect(), DatabricksDialect()])
def test_saved_values_are_read_and_written_through_the_dialect(dialect):
    table = Table()
    live = LiveJobLimits(table.query, lambda n: f"c.m.{n}", dialect, LOG)
    assert live.overrides() == {}
    sql = live.statements("test.work", Limit(per_org=40), "someone")
    assert sql[0] == "DELETE FROM c.m.job_limit WHERE kind = 'test.work'" and sql[1].startswith(
        "INSERT INTO c.m.job_limit"
    )
    assert "'someone'" in sql[1] and "40" in sql[1]
    assert live.statements("test.work", Limit(), "someone") == [sql[0]]  # every value empty: the row goes
    table.rows = [
        {"kind": "test.work", "per_person": None, "per_org": 40, "queued_per_person": None, "max_concurrent": None}
        | {"updated_by": "someone", "updated_at": "2026-12-22"}
    ]
    assert live.refresh() == {"test.work": Limit(per_org=40)}
    assert live.overrides() == {"test.work": {"per_org": 40}} and live.rows["test.work"]["updated_by"] == "someone"


def test_a_kind_name_cannot_break_out_of_its_literal():
    live = LiveJobLimits(Table().query, lambda n: n, PostgresDialect(), LOG)
    assert "kind = 'x'' OR ''1''=''1'" in live.statements("x' OR '1'='1", Limit(), "a")[0]


# ------------------------------------------------------------------ the API
class Saved:
    """Stands in for the platform table in the API tests (the SQL itself is tested on Postgres)."""

    def __init__(self):
        self.limits: dict[str, Limit] = {}
        self.rows: dict[str, dict] = {}

    def get(self):
        return dict(self.limits)

    def overrides(self):
        return {k: {n: v for n, v in lim.as_dict().items() if v is not None} for k, lim in self.limits.items()}

    def statements(self, kind, limit, actor):
        return [("save", kind, limit, actor)]

    def refresh(self):
        return self.get()

    def apply(self, statements):
        for _, kind, limit, actor in statements:
            if limit.empty:
                self.limits.pop(kind, None)
                self.rows.pop(kind, None)
            else:
                self.limits[kind] = limit
                self.rows[kind] = {"updated_by": actor, "updated_at": "now"}


def _api(with_table=True):
    from test_access_enforcement import _app as app

    application, runtime, _ = app()
    services = application.state.services
    saved = Saved() if with_table else None
    kinds = JobKindRegistry()
    kinds.register(_kind(per_org=50))
    kinds.register(_kind("test.work.local.p1"))  # a process's own variant: not listed
    fair = FairUse(per_person=2, per_org=8, overrides=saved.overrides if saved else None, source=saved)
    services._job_service = JobService(InMemoryJobStore(), InMemoryJobQueue(), kinds, fair_use=fair)
    services.execute_all = saved.apply if saved else (lambda s: None)
    return application, runtime, saved


PATH = "/api/platform/job-limits"


def _put(person, kind, body):
    return person.client.put(
        f"{PATH}/{kind}", json=body, headers={"x-lighthouse-csrf": person.client.cookies.get("lh_csrf")}
    )


def test_only_superadmins_see_and_change_job_limits():
    from test_access_enforcement import Person

    application, _, _ = _api()
    for who in ("ap-admin", "gb-admin", "ap-developer", "auditor"):  # an org admin too: it is the same for every org
        person = Person(application, who)
        assert person.get(PATH).status_code == 403, who
        assert _put(person, "test.work", {"per_org": 3}).status_code == 403, who
    assert Person(application, "platform-admin").get(PATH).status_code == 200


def test_a_superadmin_sees_every_kind_and_a_save_applies_at_once_and_is_audited():
    from test_access_enforcement import Person

    application, runtime, saved = _api()
    admin = Person(application, "platform-admin")
    body = admin.get(PATH).json()
    assert body["editable"] and [k["kind"] for k in body["kinds"]] == [ALL, "test.work"]
    work = body["kinds"][1]
    assert work["deployment"] == {"per_person": 2, "per_org": 50, "queued_per_person": 20} and work["saved"] == {}
    assert body["kinds"][0]["deployment"]["max_concurrent"] == application.state.services.profile.worker.max_concurrent

    answer = _put(admin, "test.work", {"per_person": 4, "per_org": "", "queued_per_person": 9})
    assert answer.status_code == 200, answer.text
    work = answer.json()["kinds"][1]
    assert work["in_force"] == {"per_person": 4, "per_org": 50, "queued_per_person": 9}
    assert work["deployment"]["per_person"] == 2 and work["updated_by"]
    service = application.state.services.job_service
    assert service.fair_use.limits(service.kinds.get("test.work")) == (4, 50)  # the API's limits, no restart
    events = [e for e in runtime.store.events if e["action"] == "jobs.limits.manage"]
    assert events and events[-1]["target_id"] == "test.work" and events[-1]["reason"] == "saved"

    answer = _put(admin, "test.work", {"per_person": None, "queued_per_person": None})  # back to the deployment's
    assert answer.json()["kinds"][1]["saved"] == {} and "test.work" not in saved.limits
    events = [e for e in runtime.store.events if e["action"] == "jobs.limits.manage"]
    assert events[-1]["reason"] == "reset"


def test_wrong_values_unknown_kinds_and_no_tables_are_refused_and_nothing_changes():
    from test_access_enforcement import Person

    application, _, saved = _api()
    admin = Person(application, "platform-admin")
    answer = _put(admin, "test.work", {"per_person": 0, "per_org": 3})
    assert answer.status_code == 422 and "per_person" in answer.json()["detail"]["fields"] and not saved.limits
    assert _put(admin, "test.work", {"max_concurrent": 3}).status_code == 422
    assert _put(admin, "nobody.knows", {"per_org": 3}).status_code == 404
    assert _put(admin, "test.work.local.p1", {"per_org": 3}).status_code == 404
    assert _put(admin, ALL, {"max_concurrent": 16}).status_code == 200 and saved.limits[ALL].max_concurrent == 16

    application, _, _ = _api(with_table=False)
    admin = Person(application, "platform-admin")
    assert admin.get(PATH).json()["editable"] is False
    assert _put(admin, "test.work", {"per_org": 3}).status_code == 409


def test_a_worker_starts_with_the_size_saved_in_the_app():
    from lighthouse_poc.config import load_profile
    from lighthouse_worker.main import worker_config

    profile = load_profile("local", env={})

    class Source:
        refreshed = 0

        def refresh(self):
            Source.refreshed += 1

    class Service:
        fair_use = FairUse(overrides=lambda: {ALL: {"max_concurrent": 24}}, source=Source())

    assert worker_config(profile, Service()).max_concurrent == 24
    assert Source.refreshed == 1  # read once at start: readers otherwise never wait for the table
    Service.fair_use = FairUse()
    assert worker_config(profile, Service()).max_concurrent == profile.worker.max_concurrent


def test_readers_never_wait_for_the_table(monkeypatch):
    """The job service reads the limits under a job's lock: a slow platform store must not hold a job up (self-review)."""
    import threading
    import time

    from lighthouse_poc.platform import job_limits

    release = threading.Event()

    def slow(sql):
        release.wait(5)
        return [{"kind": ALL, "per_person": 7, "per_org": None, "queued_per_person": None, "max_concurrent": None}]

    class Profile:
        class platform:
            dialect = "postgres"

    monkeypatch.setattr("lighthouse_poc.platform.dialect.dialect_for", lambda p: PostgresDialect())
    monkeypatch.setattr(
        "lighthouse_poc.platform.runtime.platform_names",
        lambda p: type("N", (), {"table": staticmethod(lambda n: n)})(),
    )
    live = job_limits.live_job_limits(Profile(), LOG, sql=(slow, None))
    started = time.monotonic()
    assert live.overrides() == {}  # the last value (none yet), at once
    assert time.monotonic() - started < 1
    release.set()
    for _ in range(50):
        if live.overrides():
            break
        time.sleep(0.05)
    assert live.overrides() == {ALL: {"per_person": 7}}  # read in the background
