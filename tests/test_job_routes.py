"""The jobs API (spec-async-jobs Q4): scoping and 404 across organizations, cancel with impact, live updates.

Signed in as the dev personas with access enforced (the same app as tests/test_access_enforcement.py). The feed is
also tested on its own: a change reaches the stream within a second, and with no wake-up at all polling still
delivers it. NOTIFY between processes: tests/test_postgres_jobs.py.
"""

import asyncio
import json
import logging
import time

from pydantic import BaseModel

from lighthouse_poc.jobs import InMemoryJobQueue, InMemoryJobStore, JobKind, JobKindRegistry, JobService, Requester
from lighthouse_poc.jobs.access import access_from_runtime
from lighthouse_poc.jobs.feed import JobFeed, JobWakeups
from tests.test_access_enforcement import Person, _app

LOG = logging.getLogger("test.job_routes")


class Req(BaseModel):
    n: int = 0


KINDS = JobKindRegistry(
    (
        JobKind("test.run", Req, permission="eval.run"),
        JobKind("test.fixed", Req, permission="eval.run", cancellable=False),
    )
)


def setup():
    app, runtime, _ = _app()
    services = app.state.services
    services._job_service = JobService(
        InMemoryJobStore(), InMemoryJobQueue(), KINDS, access=access_from_runtime(runtime), logger=LOG
    )
    return app, services


def me(person) -> Requester:
    body = person.get("/api/me").json()
    return Requester(body["principal"]["principal_id"], body.get("active_org", {}).get("org_id") or "agenticplatform")


def job_of(services, person, kind="test.run", n=0):
    return services.job_service.enqueue(me(person), kind, {"n": n}).job


def test_people_see_their_own_jobs_admins_their_organizations_and_other_organizations_none():
    app, services = setup()
    dev, admin, other = Person(app, "ap-developer"), Person(app, "ap-admin"), Person(app, "gb-developer")
    mine = job_of(services, dev)
    theirs = job_of(services, other)
    listed = dev.get("/api/jobs").json()
    assert [j["job_id"] for j in listed["items"]] == [mine.job_id] and listed["total"] == 1
    assert "dedupe_key" not in listed["items"][0]
    assert admin.get("/api/jobs").json()["total"] == 1  # job.view.all: the org's, not Benefits Team's
    assert other.get("/api/jobs").json()["total"] == 1
    for person, job_id in ((dev, theirs.job_id), (admin, theirs.job_id), (other, mine.job_id)):
        response = person.get(f"/api/jobs/{job_id}")
        assert response.status_code == 404 and response.json()["detail"]["code"] == "job_not_found"


def test_the_detail_has_events_and_how_many_wait_before_it():
    app, services = setup()
    dev = Person(app, "ap-developer")
    first, second = job_of(services, dev, n=1), job_of(services, dev, n=2)
    body = dev.get(f"/api/jobs/{second.job_id}").json()
    assert body["status"] == "queued" and body["ahead"] == 1 and [e["kind"] for e in body["events"]] == ["queued"]
    assert dev.get(f"/api/jobs/{first.job_id}").json()["ahead"] == 0


def test_lists_filter_before_paging_and_refuse_odd_pages():
    app, services = setup()
    dev = Person(app, "ap-developer")
    ids = [job_of(services, dev, n=n).job_id for n in range(12)]
    services.job_service.cancel(me(dev), ids[0])
    page = dev.get("/api/jobs?limit=10&offset=10").json()
    assert (page["total"], len(page["items"])) == (12, 2)
    assert dev.get("/api/jobs?status=cancelled").json()["total"] == 1
    assert dev.get("/api/jobs?status=queued,running").json()["total"] == 11
    assert dev.get("/api/jobs?kind=test.fixed").json()["total"] == 0
    assert dev.get("/api/jobs?limit=7").status_code == 422
    assert dev.get("/api/jobs?status=paused").status_code == 422


def test_cancel_asks_first_and_does_what_the_impact_said():
    app, services = setup()
    dev, admin = Person(app, "ap-developer"), Person(app, "ap-admin")
    queued = job_of(services, dev)
    impact = dev.get(f"/api/jobs/{queued.job_id}/impact").json()
    assert impact["blockers"] == [] and any("will not start" in e for e in impact["effects"])
    done = dev.post(f"/api/jobs/{queued.job_id}/cancel", {})
    assert done.status_code == 200 and done.json()["status"] == "cancelled"
    finished = dev.get(f"/api/jobs/{queued.job_id}/impact").json()
    assert finished["blockers"] and finished["next"]
    again = dev.post(f"/api/jobs/{queued.job_id}/cancel", {})
    assert again.status_code == 409 and again.json()["detail"]["code"] == "job_not_cancellable"
    fixed = job_of(services, dev, kind="test.fixed")
    services.job_service.start(fixed.job_id)
    assert dev.get(f"/api/jobs/{fixed.job_id}/impact").json()["blockers"]  # cannot be stopped once it runs
    other = job_of(services, admin, n=5)
    assert dev.post(f"/api/jobs/{other.job_id}/cancel", {}).status_code == 404  # not hers to see
    assert admin.post(f"/api/jobs/{job_of(services, dev, n=6).job_id}/cancel", {}).status_code == 200  # job.cancel


def test_a_viewer_sees_only_their_own_jobs_and_cannot_cancel_others():
    app, services = setup()
    job = job_of(services, Person(app, "ap-developer"))
    viewer = Person(app, "ap-viewer")
    assert viewer.get("/api/jobs").json()["total"] == 0
    assert viewer.post(f"/api/jobs/{job.job_id}/cancel", {}).status_code == 404


def test_the_stream_route_sends_ready_then_the_persons_job_changes():
    app, services = setup()
    dev, other = Person(app, "ap-developer"), Person(app, "gb-developer")
    services._job_feed = JobFeed(services.job_service, JobWakeups(None, LOG), poll=0.1)
    job_of(services, other)  # never in her stream
    mine = job_of(services, dev)
    with dev.client.stream("GET", "/api/jobs/stream?timeout=1") as response:
        assert response.status_code == 200 and response.headers["content-type"].startswith("text/event-stream")
        text = "".join(response.iter_text())
    events = [json.loads(line[6:]) for line in text.splitlines() if line.startswith("data: ")]
    assert events[0]["type"] == "ready" and events[-1]["type"] == "end"
    assert [e["job"]["job_id"] for e in events if e["type"] == "job"] == [mine.job_id]


# ------------------------------------------------------------------ the feed itself
class OwnJobsOnly:
    """Everyone may run and see jobs, but only their own (no job.view.all)."""

    def require(self, requester, permission, *, owner_id=None, job_id=None):
        return None

    def allows(self, requester, permission, *, owner_id=None, job_id=None):
        return permission != "job.view.all"


def _feed(poll=2.0, wire=True):
    service = JobService(InMemoryJobStore(), InMemoryJobQueue(), KINDS, access=OwnJobsOnly(), logger=LOG)
    feed = JobFeed(service, JobWakeups(None, LOG), poll=poll, max_poll=poll * 4, keepalive=0.5)
    if not wire:
        service._change_listeners.clear()  # as if the change came from another process without NOTIFY
    return service, feed


def _first_change(service, feed, change, requester=Requester("p1", "org-a")):
    async def go():
        events = feed.events(requester, timeout=5)
        assert (await anext(events))["type"] == "ready"
        started = time.monotonic()
        await asyncio.to_thread(change)
        async for event in events:
            if event["type"] == "job":
                await events.aclose()
                return event["job"], time.monotonic() - started
        raise AssertionError("no job event")

    return asyncio.run(go())


def test_a_change_in_this_process_reaches_the_stream_within_a_second():
    service, feed = _feed(poll=10.0)  # polling alone would take 10 s
    job, took = _first_change(service, feed, lambda: service.enqueue(Requester("p1", "org-a"), "test.run", {"n": 1}))
    assert job["status"] == "queued" and took < 1.0


def test_without_any_wake_up_polling_still_delivers_the_change():
    service, feed = _feed(poll=0.2, wire=False)
    job, took = _first_change(service, feed, lambda: service.enqueue(Requester("p1", "org-a"), "test.run", {"n": 2}))
    assert job["status"] == "queued" and took < 2.0


def test_the_stream_never_carries_another_persons_job():
    service, feed = _feed(poll=0.1)

    def two():
        service.enqueue(Requester("p2", "org-a"), "test.run", {"n": 3})  # someone else's
        service.enqueue(Requester("p1", "org-a"), "test.run", {"n": 4})

    job, _ = _first_change(service, feed, two)
    assert job["principal_id"] == "p1"
