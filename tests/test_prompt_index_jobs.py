"""PF12: the schedule, the job kind, and the check asked when a prompt list is opened (no database needed here)."""

import logging
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from lighthouse_poc.api.services import AppServices
from lighthouse_poc.config import PromptIndexConfig, load_profile
from lighthouse_poc.jobs.kinds import REGISTRY
from lighthouse_poc.jobs.schedules import SCHEDULES
from lighthouse_poc.prompt_index import changes

LOG = logging.getLogger("test_prompt_index_jobs")


def test_the_schedule_and_the_kind_are_registered_and_follow_the_profile():
    import lighthouse_poc.platform.ops_jobs  # noqa: F401 - registers them

    schedule = next(s for s in SCHEDULES.all() if s.name == "prompts.index_check")
    local, with_store = load_profile("local"), load_profile("local-postgres")
    assert schedule.every(local) == 0.0  # no operational store: no schedule
    assert schedule.every(with_store) == 300.0
    assert schedule.every(replace_index(with_store, enabled=False)) == 0.0
    assert schedule.every(replace_index(with_store, check_seconds=0)) == 0.0  # no schedule; a check can still be asked
    kind = REGISTRY.get("prompts.index_check")
    assert kind.permission == "registry.view" and kind.dedupe_while_open and kind.concurrency_limit == 1


def replace_index(profile, **changed):
    from dataclasses import replace

    return replace(profile, prompt_index=PromptIndexConfig(**{"enabled": True, "check_seconds": 300.0, **changed}))


class _Index:
    enabled = True

    def __init__(self, checked_at=None, fail=False):
        self.checked_at, self.fail = checked_at, fail

    def state(self):
        if self.fail:
            raise ConnectionError("down")
        return {"checks": {"prompts": {"checked_at": self.checked_at}} if self.checked_at else {}, "marks": []}


def _services(profile=None):
    asked = []
    fake = SimpleNamespace(
        profile=profile or load_profile("local-postgres"),
        logger=LOG,
        job_service=SimpleNamespace(enqueue_system=lambda kind, payload=None: asked.append(kind)),
    )
    return fake, asked


def _install(index):
    changes.install(SimpleNamespace(index=index))


def test_opening_a_list_asks_for_a_check_when_the_last_complete_one_is_old_or_missing():
    old = datetime.now(timezone.utc) - timedelta(minutes=30)
    for checked_at in (None, old):
        fake, asked = _services()
        _install(_Index(checked_at))
        AppServices.ask_prompt_index_check(fake)
        assert asked == ["prompts.index_check"]


def test_a_recent_check_is_not_asked_for_again_and_the_state_is_read_once_in_thirty_seconds():
    fake, asked = _services()
    _install(_Index(datetime.now(timezone.utc) - timedelta(seconds=20)))
    AppServices.ask_prompt_index_check(fake)
    assert asked == []
    _install(_Index(None))  # now it would ask, but this process looked a moment ago
    AppServices.ask_prompt_index_check(fake)
    assert asked == []


def test_nothing_is_asked_without_an_index_or_a_schedule_and_a_failure_never_reaches_the_list():
    fake, asked = _services()
    changes.install(None)
    AppServices.ask_prompt_index_check(fake)
    off, asked_off = _services(replace_index(load_profile("local-postgres"), check_seconds=0))
    _install(_Index(None))
    AppServices.ask_prompt_index_check(off)
    broken, asked_broken = _services()
    _install(_Index(fail=True))
    AppServices.ask_prompt_index_check(broken)  # must not raise
    assert asked == [] and asked_off == [] and asked_broken == []


@pytest.fixture(autouse=True)
def _restore():
    yield
    changes.install(None)


def test_the_real_kind_is_asked_as_the_system_through_a_real_job_service():
    """With ``system=True`` taken off the kind, ``enqueue_system`` refuses and the list swallows it: this test notices."""
    import logging

    import lighthouse_poc.platform.ops_jobs  # noqa: F401 - registers the kinds
    from lighthouse_poc.jobs import REGISTRY, InMemoryJobQueue, InMemoryJobStore, JobService

    queue, store = InMemoryJobQueue(), InMemoryJobStore()
    fake = SimpleNamespace(
        profile=load_profile("local-postgres"),
        logger=LOG,
        job_service=JobService(store, queue, REGISTRY, logger=logging.getLogger("test.jobs")),
    )
    _install(_Index(None))
    AppServices.ask_prompt_index_check(fake)
    assert [e.entrypoint for e in queue.entries] == ["prompts.index_check"]
    job = next(iter(store.jobs.values()))
    assert (job.principal_id, job.org_id) == (None, None)
