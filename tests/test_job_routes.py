"""The jobs API (spec-async-jobs Q4): scoping and 404 across organizations, cancel with impact, live updates.

Signed in as the dev personas with access enforced (the same app as tests/test_access_enforcement.py). The feed is
also tested on its own: a change reaches the stream within a second, and with no wake-up at all polling still
delivers it. NOTIFY between processes: tests/test_postgres_jobs.py.
"""

import asyncio
import json
import logging
import time

import pytest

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


def test_the_summary_gives_activitys_score_cards_scoped_like_the_list():
    """Q5: queued and running now, finished since the page's local midnight; another organization's never counted."""
    app, services = setup()
    dev, admin, other = Person(app, "ap-developer"), Person(app, "ap-admin"), Person(app, "gb-developer")
    running, done, failed, _waiting = (job_of(services, dev, n=n) for n in range(4))
    job_of(services, other)
    for job in (running, done, failed):
        services.job_service.start(job.job_id)
    services.job_service.succeed(done.job_id)
    services.job_service.fail(failed.job_id)
    since = "2000-01-01T00:00:00+01:00"
    body = dev.get(f"/api/jobs/summary?since={since.replace('+', '%2B')}").json()
    assert body["counts"] == {"queued": 1, "running": 1, "succeeded": 1, "failed": 1, "cancelled": 0}
    assert body["since"] == "2000-01-01T00:00:00+01:00"
    assert admin.get("/api/jobs/summary?since=2000-01-01T00:00:00Z").json()["counts"]["queued"] == 1  # the org's
    assert other.get("/api/jobs/summary?since=2000-01-01T00:00:00Z").json()["counts"] == {
        "queued": 1,
        "running": 0,
        "succeeded": 0,
        "failed": 0,
        "cancelled": 0,
    }
    future = dev.get("/api/jobs/summary?since=2999-01-01T00:00:00Z").json()["counts"]
    assert future["succeeded"] == future["failed"] == 0 and future["running"] == 1
    refused = dev.get("/api/jobs/summary?since=yesterday")
    assert refused.status_code == 422 and refused.json()["detail"]["code"] == "job_request_invalid"


def test_every_job_the_api_gives_carries_the_label_people_read():
    app, services = setup()
    dev = Person(app, "ap-developer")
    job = job_of(services, dev)
    assert dev.get("/api/jobs").json()["items"][0]["label"] == "test.run"  # no label: the kind's name
    assert dev.get(f"/api/jobs/{job.job_id}").json()["label"] == "test.run"
    from lighthouse_poc.platform import ops_jobs

    assert ops_jobs.DOCTOR.label == "Setup check" and services.job_service.label("nothing.known") == "nothing.known"


def test_a_job_that_ended_badly_carries_its_catalogued_notice_with_the_job_as_reference():
    app, services = setup()
    dev = Person(app, "ap-developer")
    job = job_of(services, dev)
    assert dev.get(f"/api/jobs/{job.job_id}").json()["notice"] is None
    services.job_service.start(job.job_id)
    services.job_service.fail(job.job_id)
    notice = dev.get(f"/api/jobs/{job.job_id}").json()["notice"]
    assert notice["code"] == "job_failed" and notice["reference"] == job.job_id and notice["retryable"] is True
    assert notice["title"] and notice["action"] and "Traceback" not in json.dumps(notice)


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


# ------------------------------------------------------------------ review of #178
def test_the_first_requests_together_get_one_job_service_and_one_feed():
    import threading

    app, _, _ = _app()
    services = app.state.services
    barrier, got = threading.Barrier(8), []

    def ask():
        barrier.wait()
        got.append((services.job_service, services.job_feed))

    threads = [threading.Thread(target=ask) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len({id(s) for s, _ in got}) == 1 and len({id(f) for _, f in got}) == 1
    assert got[0][1].service is got[0][0]


class Revocable(OwnJobsOnly):
    """Own jobs only, until ``revoke()``: then job.view is refused like a suspended account."""

    def __init__(self):
        self.revoked = False

    def require(self, requester, permission, *, owner_id=None, job_id=None):
        if self.revoked:
            from lighthouse_poc.access.errors import AccessError

            raise AccessError("job.view denied: suspended")
        return None


def test_access_lost_mid_stream_ends_it_with_the_catalogued_notice():
    from lighthouse_poc.api.errors import RULES

    access = Revocable()
    service = JobService(InMemoryJobStore(), InMemoryJobQueue(), KINDS, access=access, logger=LOG)
    feed = JobFeed(service, JobWakeups(None, LOG), poll=0.1, max_poll=0.2, keepalive=0.2, access_every=0.3)

    async def go():
        events = feed.events(Requester("p1", "org-a"), timeout=5)
        assert (await anext(events))["type"] == "ready"
        access.revoked = True
        rest = [event async for event in events]  # the stream ends by itself
        return rest

    rest = asyncio.run(go())
    assert rest[-1] == {"type": "access_changed", "notice": "job_feed_access_changed"}
    assert not feed.wakeups._subscribers
    assert "job_feed_access_changed" in {rule.code for rule in RULES}


def test_an_idle_stream_asks_nothing_until_it_is_woken():
    service, feed = _feed()
    feed.keepalive = 0.1
    reads: list[str] = []
    changes, viewer = service.changes, service.viewer
    service.changes = lambda *a: reads.append("jobs") or changes(*a)
    service.viewer = lambda *a: reads.append("access") or viewer(*a)

    async def go():
        events = feed.events(Requester("p1", "org-a"), timeout=1)
        return [event["type"] async for event in events]

    seen = asyncio.run(go())
    assert seen.count("keepalive") >= 5 and reads == ["access", "jobs"]  # once when it opened, then nothing


def test_access_is_looked_up_again_before_a_job_is_sent():
    access = Revocable()
    service = JobService(InMemoryJobStore(), InMemoryJobQueue(), KINDS, access=access, logger=LOG)
    feed = JobFeed(service, JobWakeups(None, LOG), poll=10.0, keepalive=10.0, access_every=3600)
    who = Requester("p1", "org-a")

    async def go():
        events = feed.events(who, timeout=5)
        assert (await anext(events))["type"] == "ready"
        task = asyncio.ensure_future(anext(events))
        await asyncio.sleep(0.2)  # the first read is done, the stream waits
        service._change_listeners.clear()
        service.enqueue(who, "test.run", {"n": 1})
        access.revoked = True  # revoked after the job changed, before the stream heard of it
        feed.wakeups.ping()
        return await task

    assert asyncio.run(go()) == {"type": "access_changed", "notice": "job_feed_access_changed"}


def test_a_stream_ends_itself_before_five_minutes():
    from lighthouse_poc.jobs.feed import STREAM_SECONDS

    assert STREAM_SECONDS < 300


def test_a_dropped_stream_unsubscribes_at_once():
    app, services = setup()
    dev = Person(app, "ap-developer")
    wakeups = JobWakeups(None, LOG)
    services._job_feed = JobFeed(services.job_service, wakeups, poll=5.0, keepalive=5.0)
    calls = []
    subscribe, unsubscribe = wakeups.subscribe, wakeups.unsubscribe
    wakeups.subscribe = lambda: calls.append("sub") or subscribe()
    wakeups.unsubscribe = lambda event: calls.append("unsub") or unsubscribe(event)
    with dev.client.stream("GET", "/api/jobs/stream?timeout=60") as response:
        data = next(line for line in response.iter_lines() if line.startswith("data: "))
        assert json.loads(data[6:])["type"] == "ready"
    deadline = time.monotonic() + 1.0
    while calls.count("unsub") < 1 and time.monotonic() < deadline:
        time.sleep(0.02)
    assert calls == ["sub", "unsub"] and not wakeups._subscribers  # closed now, not after the 5 s keepalive or a GC


def test_a_burst_of_120_changes_goes_out_in_one_cycle():
    from lighthouse_poc.jobs.service import FairUse

    service = JobService(
        InMemoryJobStore(),
        InMemoryJobQueue(),
        KINDS,
        access=OwnJobsOnly(),
        fair_use=FairUse(queued_per_person=500),
        logger=LOG,
    )
    service._change_listeners.clear()  # no wake-ups: each cycle is one poll
    feed = JobFeed(service, JobWakeups(None, LOG), poll=0.4, max_poll=0.4, keepalive=5.0)

    async def go():
        events = feed.events(Requester("p1", "org-a"), timeout=10)
        assert (await anext(events))["type"] == "ready"
        await asyncio.to_thread(
            lambda: [service.enqueue(Requester("p1", "org-a"), "test.run", {"n": n}) for n in range(120)]
        )
        times = []
        async for event in events:
            if event["type"] == "job":
                times.append(time.monotonic())
                if len(times) == 120:
                    break
        await events.aclose()
        return times

    times = asyncio.run(go())
    assert len(times) == 120 and times[-1] - times[0] < 0.2  # one cycle, not three polls of 0.4 s


# ------------------------------------------------------------------ second review of #178
def test_a_stream_that_is_never_sent_holds_no_subscription():
    service, feed = _feed(poll=5.0)

    async def go():
        events = feed.events(Requester("p1", "org-a"), timeout=5)
        assert (await anext(events))["type"] == "ready"  # what the route reads before the response starts
        return set(feed.wakeups._subscribers)

    assert asyncio.run(go()) == set()  # the client left before the first frame: nothing to leak


def test_a_closed_event_loop_does_not_stop_the_other_wake_ups():
    wakeups = JobWakeups(None, LOG)
    dead = asyncio.new_event_loop()
    dead.close()
    wakeups._subscribers.add((dead, asyncio.Event()))

    async def go():
        live = wakeups.subscribe()
        wakeups.ping()
        await asyncio.wait_for(live.wait(), timeout=1.0)
        return len(wakeups._subscribers)

    assert asyncio.run(go()) == 1  # the live stream was woken; the dead one dropped


def test_listening_without_any_notify_yet_still_polls():
    """A pooler can accept LISTEN and drop every NOTIFY: until one arrives, the stream polls instead of waiting 15 s."""
    service, feed = _feed(poll=0.2, wire=False)
    feed.keepalive = 15.0
    feed.wakeups.listening = True  # as if LISTEN succeeded through a pooler
    job, took = _first_change(service, feed, lambda: service.enqueue(Requester("p1", "org-a"), "test.run", {"n": 5}))
    assert job["status"] == "queued" and took < 2.0


def test_health_names_the_queue_in_use(monkeypatch):
    app, services = setup()
    report = services.status._queue_report()
    assert report == {"setting": "none", "in_use": "memory", "survives_restart": False, "worker": "embedded"}


def test_a_store_without_the_queue_package_says_what_to_install(monkeypatch):
    import sys

    from lighthouse_poc.exceptions import ConfigurationError
    from lighthouse_poc.jobs import PgQueuerJobQueue

    monkeypatch.setitem(sys.modules, "pgqueuer.domain.settings", None)
    with pytest.raises(ConfigurationError, match="requirements.txt"):
        PgQueuerJobQueue("lighthouse_ops", "lh_")
