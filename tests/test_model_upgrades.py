"""Model upgrades (MM3, revision 0041, ADR-055): the rules of a start (MM-D3, MM-D7, MM-D9), two evaluations of every prompt
queued all or none, the state of an item read from its jobs and what is current, cancel, evaluating again, and the routes.
Underwriting and a claims prompt are used side by side: nothing here is about one use case."""

from __future__ import annotations

import dataclasses
import logging
import threading
from datetime import date, datetime, timezone

import pytest

from lighthouse_poc.jobs.model import Job, JobStatus
from lighthouse_poc.platform.model_upgrades import (
    CatalogFacts,
    Context,
    Item,
    ModelUpgrades,
    Now,
    Pin,
    Upgrade,
    UpgradeClosed,
    UpgradeConflict,
    UpgradeInvalid,
    UpgradeNoRoom,
    UpgradeNotFound,
    item_state,
    replacement_problems,
)
from lighthouse_poc.platform.model_upgrades.records import OPEN

LOG = logging.getLogger("test")
ORG, OTHER = "org-a", "org-b"
UNDERWRITING, CLAIMS = "ws.s.underwriting_triage", "ws.s.claim_settlement_review"
WHO = type("Who", (), {"principal_id": "person-1", "org_id": ORG})()


def _pin(version="3", use_case="underwriting_triage", dataset=None, digest="digest:aaaa1111"):
    return Pin(version, use_case, dataset, digest, f"spec:{use_case}:1", "judge", 12)


# ------------------------------------------------------------------ fakes
class MemoryStore:
    """What ``UpgradeStore`` keeps, in dicts, with the same refusals."""

    def __init__(self):
        self.upgrades: dict[str, Upgrade] = {}
        self.items: dict[tuple[str, str], Item] = {}
        self.fail_create = False

    def create(self, upgrade, items):
        if self.fail_create:
            raise RuntimeError("the database refused")
        if self.open_of_model(upgrade.org_id, upgrade.model_key):
            return False
        self.upgrades[upgrade.upgrade_id] = upgrade
        self.items.update({(i.upgrade_id, i.prompt_name): i for i in items})
        return True

    def get(self, org_id, upgrade_id):
        u = self.upgrades.get(upgrade_id)
        if u is None or u.org_id != org_id:
            return None
        return u, sorted((i for (uid, _), i in self.items.items() if uid == upgrade_id), key=lambda i: i.prompt_name)

    def listed(self, org_id, status=None, limit=10, offset=0):
        rows = [u for u in self.upgrades.values() if u.org_id == org_id and (status is None or u.status == status)]
        return rows[offset : offset + limit], len(rows)

    def open_prompts(self, org_id):
        return {
            n: u
            for (u, n), _ in self.items.items()
            if self.upgrades[u].org_id == org_id and self.upgrades[u].status == OPEN
        }

    def open_of_model(self, org_id, model_key):
        return next(
            (u for u in self.upgrades.values() if (u.org_id, u.model_key, u.status) == (org_id, model_key, OPEN)), None
        )

    def repin(self, upgrade_id, prompt, pin, baseline, candidate):
        old = self.items[(upgrade_id, prompt)]
        self.items[(upgrade_id, prompt)] = dataclasses.replace(
            old,
            prompt_version=pin.prompt_version,
            dataset_name=pin.dataset_name,
            dataset_version=pin.dataset_version,
            scorer_version=pin.scorer_version,
            baseline_job_id=baseline,
            candidate_job_id=candidate,
            baseline_run_id=None,
            candidate_run_id=None,
            decision=None,
        )

    def set_runs(self, upgrade_id, prompt, *, baseline=None, candidate=None):
        """As the SQL does: a run goes only where the item still has that job and no run yet."""
        old = self.items[(upgrade_id, prompt)]
        changes = {}
        if baseline and old.baseline_job_id == baseline[0] and old.baseline_run_id is None:
            changes["baseline_run_id"] = baseline[1]
        if candidate and old.candidate_job_id == candidate[0] and old.candidate_run_id is None:
            changes["candidate_run_id"] = candidate[1]
        self.items[(upgrade_id, prompt)] = dataclasses.replace(old, **changes)

    def items_of(self, upgrade_ids):
        self.item_reads = getattr(self, "item_reads", 0) + 1
        return {u: [i for (uid, _), i in sorted(self.items.items()) if uid == u] for u in upgrade_ids}

    def close(self, upgrade_id, status, by, at=None):
        u = self.upgrades[upgrade_id]
        if u.status == OPEN:
            self.upgrades[upgrade_id] = dataclasses.replace(u, status=status, closed_by=by)


class MemoryJobs:
    """eval.run jobs: all queued or none, with a waiting limit, and whatever the test sets them to."""

    def __init__(self, limit=10):
        self.jobs: dict[str, Job] = {}
        self.payloads: list[dict] = []
        self.limit, self.stopped, self.fail_next = limit, [], False
        self.open_same: dict[
            str, str
        ] = {}  # model -> an identical evaluation that is already open (shared, not created)
        self.state_reads, self.after_states = 0, None

    def room(self, requester, kind):
        waiting = sum(j.status is JobStatus.QUEUED for j in self.jobs.values())
        return waiting, self.limit

    def start(self, requester, payloads):
        if self.fail_next:
            raise RuntimeError("the queue refused")  # nothing was queued
        waiting, limit = self.room(requester, "eval.run")
        if waiting + len(payloads) > limit:
            raise RuntimeError("waiting limit")
        ids = []
        for payload in payloads:
            if payload["model"] in self.open_same:  # the person's own identical evaluation is shared
                ids.append((self.open_same[payload["model"]], False))
                continue
            job_id = f"job-{len(self.jobs) + 1}"
            self.jobs[job_id] = Job(job_id=job_id, kind="eval.run", status=JobStatus.QUEUED)
            self.payloads.append(payload)
            ids.append((job_id, True))
        return ids

    def states(self, ids):
        self.state_reads += 1
        found = {i: self.jobs[i] for i in ids if i in self.jobs}
        if self.after_states is not None:  # something else happens between this read and what follows it
            hook, self.after_states = self.after_states, None
            hook()
        return found

    def stop(self, job_id):
        self.stopped.append(job_id)
        job = self.jobs.get(job_id)
        if job is not None and job.status.open:
            self.jobs[job_id] = dataclasses.replace(job, status=JobStatus.CANCELLED)

    def finish(self, job_id, run="run", verdict="READY", score=0.8, status=JobStatus.SUCCEEDED):
        self.jobs[job_id] = dataclasses.replace(
            self.jobs[job_id],
            status=status,
            result_ref=run if status is JobStatus.SUCCEEDED else None,
            result={"run_id": run, "verdict": verdict, "combined_score": score, "cases": 12}
            if status is JobStatus.SUCCEEDED
            else None,
        )


class World:
    """The catalog, notices, register and what is current now: the answers the platform would give."""

    def __init__(self):
        self.models = {
            "medium": ("chat", "approved", "qwen"),
            "alt-next": ("chat", "candidate", "qwen"),
            "alt-llama": ("chat", "candidate", "llama"),
            "judge": ("chat", "approved", "gemma"),
            "embed": ("embeddings", "approved", "bge"),
            "old": ("chat", "retired", "qwen"),
            "unavailable": ("chat", "unavailable", "qwen"),
            "gemma-big": ("chat", "candidate", "Gemma"),
        }
        self.notices: set[str] = set()
        self.not_offered: set[str] = set()
        self.unread: dict[str, Now] = {}
        self.published = {UNDERWRITING: "3", CLAIMS: "5"}
        self.digest = {UNDERWRITING: "digest:aaaa1111", CLAIMS: "digest:aaaa1111"}

    def now(self, prompt):
        return self.unread.get(prompt) or Now(self.published.get(prompt), self.digest.get(prompt), 14)

    def context(self):
        return Context(
            catalog=lambda: CatalogFacts(self.models),
            has_notice=lambda k: k in self.notices,
            cutoff_on=lambda k: date(2027, 3, 31) if k == "medium" else None,
            offered=lambda k: k not in self.not_offered,
            judge_key=lambda: "judge",
            judge_family=lambda: "gemma",
            current=lambda prompt, dataset: self.now(prompt),
            agents=lambda key, use_case: [{"agent_id": "a1", "name": "Agent", "model_key": key}],
        )


@pytest.fixture
def world():
    store, jobs, w = MemoryStore(), MemoryJobs(), World()
    return type(
        "W", (), {"store": store, "jobs": jobs, "world": w, "svc": ModelUpgrades(store, jobs, w.context(), LOG)}
    )


def _start(w, prompts=None, model="medium", replacement="alt-next", org=ORG):
    pins = prompts or {UNDERWRITING: _pin(), CLAIMS: _pin("5", "claim_settlement_review")}
    return w.svc.start(WHO, org, model, replacement, pins, new_id=iter(f"u{n}" for n in range(1, 50)).__next__)


# ------------------------------------------------------------------ the replacement (MM-D7, MM-D9)
@pytest.mark.parametrize(
    ("model", "replacement", "field"),
    [
        ("embed", "alt-next", "model_key"),  # only app chat models are replaced
        ("medium", "embed", "replacement_key"),  # the replacement answers
        ("medium", "medium", "replacement_key"),
        ("medium", "old", "replacement_key"),  # not retired
        ("medium", "unavailable", "replacement_key"),  # approved or candidate
        ("medium", "gemma-big", "replacement_key"),  # of the judge's family, in any case or spacing
        ("medium", "nobody", "replacement_key"),
        ("nobody", "alt-next", "model_key"),
    ],
)
def test_the_replacement_rules_name_the_field_that_is_wrong(world, model, replacement, field):
    problems = replacement_problems(
        model, replacement, CatalogFacts(world.world.models), lambda k: False, lambda k: True, "gemma"
    )
    assert set(problems) == {field}


def test_a_replacement_with_a_notice_or_outside_the_register_is_refused_and_a_fair_one_is_not(world):
    facts = CatalogFacts(world.world.models)
    assert replacement_problems("medium", "alt-next", facts, lambda k: False, lambda k: True, "gemma") == {}
    assert (
        "end-of-life"
        in replacement_problems("medium", "alt-next", facts, lambda k: True, lambda k: True, "gemma")["replacement_key"]
    )
    assert (
        "register"
        in replacement_problems("medium", "alt-next", facts, lambda k: False, lambda k: False, "gemma")[
            "replacement_key"
        ]
    )


# ------------------------------------------------------------------ starting
def test_a_start_queues_two_evaluations_per_prompt_that_differ_only_in_the_model(world):
    upgrade, items = _start(world)
    assert upgrade.status == OPEN and [i.prompt_name for i in items] == [UNDERWRITING, CLAIMS]
    pairs = [world.jobs.payloads[0:2], world.jobs.payloads[2:4]]
    for base, new in pairs:
        assert {k: v for k, v in base.items() if k != "model"} == {k: v for k, v in new.items() if k != "model"}
        assert (base["model"], new["model"]) == ("medium", "alt-next")
        assert base["judge_model"] == "judge" and base["judges"] is True  # one judge for both (MM-D6)
    assert [p["version"] for p in world.jobs.payloads[::2]] == ["3", "5"]  # each prompt's own published version
    first = world.store.items[(upgrade.upgrade_id, UNDERWRITING)]
    assert (first.baseline_job_id, first.candidate_job_id) == ("job-1", "job-2")
    assert first.dataset_version == "digest:aaaa1111" and first.scorer_version == "spec:underwriting_triage:1"
    assert first.judge_model_key == "judge" and first.use_case_id == "underwriting_triage"  # not a claims use case


def test_a_golden_dataset_is_named_in_both_jobs_and_left_out_for_the_seed_file(world):
    _start(world, {UNDERWRITING: _pin(dataset="mlflow:uw_golden")})
    assert [p["dataset"] for p in world.jobs.payloads] == ["mlflow:uw_golden"] * 2
    other = type("W2", (), {})()
    other.store, other.jobs = MemoryStore(), MemoryJobs()
    other.svc = ModelUpgrades(other.store, other.jobs, World().context(), LOG)
    _start(other, {CLAIMS: _pin("5", "claim_settlement_review", dataset=None)})
    assert all("dataset" not in p for p in other.jobs.payloads)


def test_nothing_is_queued_when_the_queue_refuses_and_nothing_is_kept_when_the_database_does(world):
    world.jobs.fail_next = True
    with pytest.raises(RuntimeError):
        _start(world)
    assert world.jobs.jobs == {} and world.store.upgrades == {}
    world.jobs.fail_next = False
    world.store.fail_create = True
    with pytest.raises(RuntimeError):
        _start(world)
    assert set(world.jobs.stopped) == set(world.jobs.jobs)  # what was queued is stopped again, none left running


def test_with_too_little_room_it_says_how_many_prompts_fit_now_and_queues_nothing(world):
    world.jobs.limit = 5
    with pytest.raises(UpgradeNoRoom) as caught:
        _start(world, {f"ws.s.p{i}": _pin() for i in range(3)})  # six evaluations, room for five
    assert (caught.value.fits, caught.value.wanted) == (2, 3)
    assert world.jobs.jobs == {} and world.store.upgrades == {}
    _start(world, {f"ws.s.p{i}": _pin() for i in range(2)})  # two prompts do fit
    assert len(world.jobs.jobs) == 4


def test_two_starts_at_once_for_one_model_make_one_upgrade(world):
    results, errors = [], []

    def go():
        try:
            results.append(_start(world, {UNDERWRITING: _pin()})[0].upgrade_id)
        except (UpgradeConflict, UpgradeInvalid) as exc:
            errors.append(exc)

    threads = [threading.Thread(target=go) for _ in range(4)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(results) == 1 and len(errors) == 3 and len(world.store.upgrades) == 1
    assert len(world.jobs.jobs) == 2  # only the winner queued anything


def test_an_open_upgrade_of_the_model_and_a_prompt_in_another_open_upgrade_are_refused(world):
    _start(world, {UNDERWRITING: _pin()})
    with pytest.raises(UpgradeConflict):
        _start(world, {CLAIMS: _pin("5")})  # the same model again
    world.world.models["medium2"] = ("chat", "approved", "qwen")
    with pytest.raises(UpgradeInvalid) as caught:
        _start(world, {UNDERWRITING: _pin()}, model="medium2")  # a prompt already in an open upgrade
    assert "underwriting_triage" in caught.value.fields["prompts"]
    assert _start(world, {UNDERWRITING: _pin()}, org=OTHER)  # another organization has its own upgrades


@pytest.mark.parametrize("prompts", [{}, {f"ws.s.p{i}": None for i in range(21)}])
def test_a_start_needs_one_to_twenty_prompts(world, prompts):
    with pytest.raises(UpgradeInvalid) as caught:
        world.svc.start(WHO, ORG, "medium", "alt-next", {k: _pin() for k in prompts})
    assert "prompts" in caught.value.fields and world.jobs.jobs == {}


# ------------------------------------------------------------------ the state of an item
def _item(**kw):
    base = dict(upgrade_id="u", prompt_name="p", prompt_version="3", baseline_job_id="b", candidate_job_id="c")
    return Item(**{**base, **kw})


def _job(status, ref=None):
    return Job(job_id="x", kind="eval.run", status=JobStatus(status), result_ref=ref)


@pytest.mark.parametrize(
    ("baseline", "candidate", "outdated", "state"),
    [
        (_job("queued"), _job("queued"), False, "evaluating"),
        (_job("succeeded", "r1"), _job("running"), False, "evaluating"),
        (_job("succeeded", "r1"), _job("failed"), False, "failed"),
        (_job("cancelled"), _job("succeeded", "r2"), False, "failed"),
        (_job("succeeded", "r1"), _job("succeeded"), False, "failed"),  # finished, but no run came out of it
        (None, None, False, "failed"),  # jobs gone and no runs kept
        (_job("succeeded", "r1"), _job("succeeded", "r2"), False, "to_review"),
        (_job("succeeded", "r1"), _job("succeeded", "r2"), True, "outdated"),
        (_job("failed"), _job("failed"), True, "failed"),  # a failure is shown before "outdated"
    ],
)
def test_the_state_comes_from_the_jobs_and_what_is_current(baseline, candidate, outdated, state):
    assert item_state(_item(), baseline, candidate, outdated) == state


def test_a_kept_run_counts_when_the_job_has_been_cleaned_up_and_decisions_and_switches_show():
    kept = _item(baseline_run_id="r1", candidate_run_id="r2")
    assert item_state(kept, None, None, False) == "to_review"
    assert item_state(dataclasses.replace(kept, decision="rejected"), None, None, False) == "rejected"
    assert item_state(dataclasses.replace(kept, decision="approved"), None, None, False) == "approved"
    switched = dataclasses.replace(kept, switched_at=datetime.now(timezone.utc))
    assert item_state(switched, None, None, True) == "switched"
    assert (
        item_state(dataclasses.replace(switched, rolled_back_at=datetime.now(timezone.utc)), None, None, False)
        == "rolled_back"
    )


def test_reading_gives_the_shape_the_spec_fixes_with_real_runs_and_keeps_the_run_ids(world):
    upgrade, _ = _start(world)
    for n, job in enumerate(world.jobs.jobs):
        world.jobs.finish(
            job, run=f"run-{n + 1}", verdict="READY" if n % 2 == 0 else "NEEDS REVIEW", score=0.84 - n / 100
        )
    shown = world.svc.read(ORG, upgrade.upgrade_id)
    assert (
        shown["model_key"] == "medium" and shown["replacement_key"] == "alt-next" and shown["cutoff_on"] == "2027-03-31"
    )
    first = next(i for i in shown["items"] if i["prompt_name"] == UNDERWRITING)
    assert first["state"] == "to_review" and first["use_case_id"] == "underwriting_triage"
    assert first["baseline"]["run_id"] == "run-1" and first["baseline"]["verdict"] == "READY"
    assert first["candidate"]["run_id"] == "run-2" and first["candidate"]["combined_score"] == pytest.approx(0.83)
    assert first["dataset"] == {
        "name": None,
        "version": "digest:aaaa1111",
        "cases": 14,
    }  # the shape fixes the cases too
    assert first["agents"][0]["agent_id"] == "a1"
    assert first["cases"] is None and first["decision"] is None  # better, same, worse: MM4
    assert first["can"] == {"evaluate": True, "decide": False, "switch": False, "rollback": False}
    kept = world.store.items[(upgrade.upgrade_id, UNDERWRITING)]
    assert (kept.baseline_run_id, kept.candidate_run_id) == (
        "run-1",
        "run-2",
    )  # the job's result may be cleaned up later
    assert "text" not in str(shown).lower().replace("context", "")  # no prompt or answer text, only IDs and numbers


def test_publishing_another_version_or_changing_the_golden_set_makes_the_item_outdated(world):
    upgrade, _ = _start(world, {UNDERWRITING: _pin(), CLAIMS: _pin("5", "claim_settlement_review")})
    for job in world.jobs.jobs:
        world.jobs.finish(job)
    states = lambda: {i["prompt_name"]: i["state"] for i in world.svc.read(ORG, upgrade.upgrade_id)["items"]}  # noqa: E731
    assert set(states().values()) == {"to_review"}
    world.world.published[UNDERWRITING] = "4"  # a new version was published
    world.world.digest[CLAIMS] = "digest:bbbb2222"  # the golden set changed
    assert states() == {UNDERWRITING: "outdated", CLAIMS: "outdated"}
    world.world.published[UNDERWRITING] = None  # unpublished: still not the one evaluated
    assert states()[UNDERWRITING] == "outdated"


def test_a_failed_job_shows_failed_and_can_be_run_again_and_a_restart_in_between_changes_nothing(world):
    upgrade, items = _start(world, {UNDERWRITING: _pin()})
    base, cand = items[0].baseline_job_id, items[0].candidate_job_id
    world.jobs.finish(base, run="r1")
    world.jobs.jobs[cand] = dataclasses.replace(world.jobs.jobs[cand], status=JobStatus.RUNNING)
    state = lambda: world.svc.read(ORG, upgrade.upgrade_id)["items"][0]["state"]  # noqa: E731
    assert state() == "evaluating"
    # the worker is lost: the job is queued again and picked up by another one; the item says the same throughout
    world.jobs.jobs[cand] = dataclasses.replace(world.jobs.jobs[cand], status=JobStatus.QUEUED)
    assert state() == "evaluating"
    world.jobs.finish(cand, status=JobStatus.FAILED)
    assert state() == "failed"
    pin = _pin("3", dataset="mlflow:uw_golden", digest="digest:cccc3333")
    again = world.svc.evaluate_again(WHO, ORG, upgrade.upgrade_id, UNDERWRITING, pin)
    assert (again.baseline_job_id, again.candidate_job_id) == ("job-3", "job-4") and again.baseline_run_id is None
    assert state() == "evaluating"  # both runs are replaced, also the one that had finished
    kept = world.store.items[(upgrade.upgrade_id, UNDERWRITING)]
    assert kept.dataset_version == "digest:cccc3333" and kept.baseline_run_id is None


def test_evaluating_again_is_refused_while_running_after_a_cancel_and_for_another_organization(world):
    upgrade, items = _start(world, {UNDERWRITING: _pin()})
    with pytest.raises(UpgradeConflict):
        world.svc.evaluate_again(WHO, ORG, upgrade.upgrade_id, UNDERWRITING, _pin())  # still running
    with pytest.raises(UpgradeNotFound):
        world.svc.evaluate_again(WHO, OTHER, upgrade.upgrade_id, UNDERWRITING, _pin())
    with pytest.raises(UpgradeNotFound):
        world.svc.evaluate_again(WHO, ORG, upgrade.upgrade_id, "ws.s.not_in_it", _pin())
    world.svc.cancel(ORG, upgrade.upgrade_id, "person-1")
    with pytest.raises(UpgradeClosed):
        world.svc.evaluate_again(WHO, ORG, upgrade.upgrade_id, UNDERWRITING, _pin())


# ------------------------------------------------------------------ cancel
def test_cancel_stops_the_open_jobs_keeps_the_finished_runs_and_frees_the_model(world):
    upgrade, items = _start(world, {UNDERWRITING: _pin()})
    base, cand = items[0].baseline_job_id, items[0].candidate_job_id
    world.jobs.finish(base, run="r1")
    impact = world.svc.impact(ORG, upgrade.upgrade_id)
    assert (
        not impact.blockers
        and any("1 evaluation" in e for e in impact.effects)
        and any("1 finished run" in e for e in impact.effects)
    )
    done = world.svc.cancel(ORG, upgrade.upgrade_id, "person-2")
    assert done.status == "cancelled" and cand in world.jobs.stopped
    kept = world.store.items[(upgrade.upgrade_id, UNDERWRITING)]
    assert kept.baseline_run_id == "r1"  # the finished run is kept
    assert world.store.upgrades[upgrade.upgrade_id].closed_by == "person-2"
    assert world.svc.impact(ORG, upgrade.upgrade_id).blockers  # nothing left to cancel
    with pytest.raises(UpgradeClosed):
        world.svc.cancel(ORG, upgrade.upgrade_id, "person-2")
    assert _start(world, {UNDERWRITING: _pin()})  # the model can be replaced again


def test_another_organizations_upgrade_is_not_found_by_read_cancel_or_impact(world):
    upgrade, _ = _start(world, {UNDERWRITING: _pin()})
    for call in (
        lambda: world.svc.read(OTHER, upgrade.upgrade_id),
        lambda: world.svc.cancel(OTHER, upgrade.upgrade_id, "x"),
        lambda: world.svc.impact(OTHER, upgrade.upgrade_id),
    ):
        with pytest.raises(UpgradeNotFound):
            call()
    assert world.svc.listed(OTHER, None, 10, 0) == ([], 0) and world.svc.listed(ORG, None, 10, 0)[1] == 1
    assert world.svc.listed(ORG, "cancelled", 10, 0)[1] == 0


# ------------------------------------------------------------------ the routes
PATH = "/api/platform/model-upgrades"
START = {"model_key": "medium", "replacement_key": "alt-next", "prompts": [UNDERWRITING]}


def _app(monkeypatch):
    from test_model_register import Fixture

    return Fixture(monkeypatch, mode="warn")


def test_only_people_who_may_run_evaluations_start_cancel_or_repeat_an_upgrade(monkeypatch):
    fixture = _app(monkeypatch)
    for who in ("ap-viewer", "auditor"):
        person = fixture.person(who)
        assert person.post(PATH, START).status_code == 403, who
        assert person.post(f"{PATH}/u1/cancel", {}).status_code == 403, who
        assert person.post(f"{PATH}/u1/items/{UNDERWRITING}/evaluate", {}).status_code == 403, who
        assert person.get(f"{PATH}/u1/impact").status_code == 403, who
    assert fixture.sql == []


def test_a_start_refuses_unknown_fields_and_an_empty_or_too_long_list_of_prompts(monkeypatch):
    admin = _app(monkeypatch).person("ap-admin")
    assert admin.post(PATH, {**START, "org_id": "other"}).status_code == 422  # bodies refuse unknown fields
    assert admin.post(PATH, {**START, "prompts": []}).status_code == 422
    assert admin.post(PATH, {**START, "prompts": [f"p{i}" for i in range(21)]}).status_code == 422
    assert admin.get(f"{PATH}?limit=7").status_code == 422  # page sizes are 10, 25, 50 or 100


def test_another_organizations_prompt_in_the_body_is_a_plain_404(monkeypatch):
    from lighthouse_poc.access.errors import PromptNotShared
    from lighthouse_poc.access.model import Decision

    fixture = _app(monkeypatch)

    def not_shared(name, request, works_on=False):
        raise PromptNotShared(Decision(False, "eval.run", "not_shared", "a prompt", "p", "org"))

    fixture.application.state.own_prompt = not_shared
    fixture.application.state.checked_golden_set = lambda *a, **k: (None, 5)
    answer = fixture.person("ap-admin").post(PATH, START)
    assert answer.status_code == 404 and "no prompt" in answer.json()["detail"].lower()
    assert fixture.sql == []


def test_a_start_that_cannot_fit_says_how_many_prompts_do(monkeypatch):
    from lighthouse_poc.api import model_upgrades

    fixture = _app(monkeypatch)
    fixture.application.state.own_prompt = lambda *a, **k: None
    fixture.application.state.checked_golden_set = lambda *a, **k: ("mlflow:g", 5)
    pins = {}
    kind = type(fixture.services)
    registry = type("R", (), {"published_template": lambda self, n: ("3", None)})()
    catalog = type(
        "C",
        (),
        {
            "eval_records": lambda self, p, d: (d, [{"inputs": {"a": 1}}]),
            "eval_options": lambda self, p: {"spec": {"name": "uw", "scorer_version": "v1"}},
        },
    )()
    monkeypatch.setattr(kind, "registry_service", property(lambda self: registry))
    monkeypatch.setattr(fixture.services, "catalog", catalog)

    def no_room(self, requester, org_id, model_key, replacement_key, given):
        pins.update(given)
        raise UpgradeNoRoom(2, 3)

    monkeypatch.setattr(model_upgrades.ModelUpgrades, "start", no_room)
    answer = fixture.person("ap-admin").post(PATH, {**START, "prompts": ["a", "b", "c", "a"]})
    assert answer.status_code == 409 and answer.json()["detail"]["code"] == "model_upgrade_no_room"
    assert "Only 2 of 3 prompts fit now" in answer.json()["detail"]["message"]
    assert list(pins) == ["a", "b", "c"]  # a prompt named twice is one
    assert pins["a"].dataset_version.startswith("digest:") and pins["a"].prompt_version == "3"


def test_every_refusal_of_an_upgrade_is_a_catalogued_notice_with_one_next_step():
    from lighthouse_poc.api.errors import CATALOG

    for exc, code, status in (
        (UpgradeConflict("zz-raw-text of an open upgrade"), "model_upgrade_conflict", 409),
        (UpgradeClosed("zz-raw-text: closed"), "model_upgrade_closed", 409),
    ):
        notice = CATALOG.classify(exc)
        assert (notice.code, notice.status) == (code, status)
        assert "zz-raw-text" not in notice.message  # never the raw exception text
        assert notice.action.startswith("Please")


def test_a_refused_upgrade_is_logged_as_a_refusal_and_not_as_a_fault_with_a_traceback(caplog):
    """Found on a real workspace, twice: a 409 for an open upgrade was logged as an error with a traceback, and again
    by the server after the catch-all handler had answered (it re-raises): only a handler of the type's own stops that.
    A client that raises server exceptions shows it: the answer must come back without an exception escaping."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from lighthouse_poc.api.errors import install_error_handlers
    from lighthouse_poc.api.model_upgrades import install_refusal_handlers

    app = FastAPI()
    install_error_handlers(app, logging.getLogger("test.api"))
    install_refusal_handlers(app, logging.getLogger("test.api"))

    @app.get("/conflict")
    def conflict():
        raise UpgradeConflict("zz-raw-text: an open upgrade")

    @app.get("/closed")
    def closed():
        raise UpgradeClosed("zz-raw-text: closed")

    @app.get("/fault")
    def fault():
        raise RuntimeError("a real fault")

    with caplog.at_level(logging.INFO):
        refused = TestClient(app).get("/conflict")  # raises when the exception escapes the handler
        ended = TestClient(app).get("/closed")
        failed = TestClient(app, raise_server_exceptions=False).get("/fault")
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "model_upgrade_conflict"
    assert ended.status_code == 409 and ended.json()["detail"]["code"] == "model_upgrade_closed"
    assert "zz-raw-text" not in refused.text + ended.text
    refusal = [r for r in caplog.records if r.getMessage() == "api_request_refused"]
    assert len(refusal) == 2 and all(r.levelno == logging.WARNING and r.exc_info is None for r in refusal)
    assert [r for r in caplog.records if r.getMessage() == "api_request_failed"]  # a real fault is still an error
    assert failed.status_code == 500


def test_a_start_that_loses_a_write_race_is_the_same_conflict_and_a_real_failure_is_not_hidden():
    """Found on a real workspace: Delta fails the losers of concurrent starts (DELTA_CONCURRENT_APPEND); they must get the
    answer of a start that saw the open upgrade, not a database error."""
    from lighthouse_poc.platform.dialect import DatabricksDialect
    from lighthouse_poc.platform.model_upgrades import UpgradeStore

    at = datetime(2026, 12, 24, tzinfo=timezone.utc)
    mine = Upgrade("mine", ORG, "medium", "alt-next", "open", "person-1", at)
    open_row = {
        c: getattr(Upgrade("winner", ORG, "medium", "alt-next", "open", "person-2", at), c)
        for c in Upgrade.__dataclass_fields__
    }

    def conflict(sql):
        raise RuntimeError("[DELTA_CONCURRENT_APPEND.ROW_LEVEL_CHANGES] Transaction conflict detected")

    store = UpgradeStore(lambda sql: [open_row], conflict, lambda t: f"c.m.{t}", DatabricksDialect())
    assert store.create(mine, []) is False  # the other start won
    nobody = UpgradeStore(lambda sql: [], conflict, lambda t: f"c.m.{t}", DatabricksDialect())
    with pytest.raises(RuntimeError):  # no open upgrade of anybody's: it is a real failure and is shown as one
        nobody.create(mine, [])


def test_the_no_room_notice_says_the_number_in_words_and_is_a_409_to_try_again():
    from lighthouse_poc.api.errors import CATALOG

    notice = CATALOG.classify(UpgradeNoRoom(2, 3))
    assert (notice.code, notice.status, notice.retryable) == ("model_upgrade_no_room", 409, True)
    assert "Only 2 of 3 prompts fit now" in notice.message and notice.action.startswith("Please")


# ------------------------------------------------------------------ review fixes (#262)
def test_a_read_that_began_before_evaluate_again_cannot_put_the_earlier_runs_on_the_new_pin(world):
    """The runs of version 3 must never sit on an item that is now pinned to version 4 (MM5 approves on that evidence)."""
    upgrade, items = _start(world, {UNDERWRITING: _pin()})
    for job in world.jobs.jobs:
        world.jobs.finish(job, run=f"old-{job}")
    # the read has taken the item and the jobs when somebody evaluates the prompt again on version 4
    world.jobs.after_states = lambda: world.svc.evaluate_again(WHO, ORG, upgrade.upgrade_id, UNDERWRITING, _pin("4"))
    world.svc.read(ORG, upgrade.upgrade_id)
    now = world.store.items[(upgrade.upgrade_id, UNDERWRITING)]
    assert now.prompt_version == "4" and (now.baseline_run_id, now.candidate_run_id) == (None, None)
    assert (
        world.svc.read(ORG, upgrade.upgrade_id)["items"][0]["state"] == "evaluating"
    )  # not "to_review" on old evidence


def test_a_run_is_written_only_where_the_item_still_has_that_job_and_no_run():
    from lighthouse_poc.platform.dialect import PostgresDialect
    from lighthouse_poc.platform.model_upgrades import UpgradeStore

    sent: list[str] = []
    UpgradeStore(lambda sql: [], sent.append, lambda t: f"c.m.{t}", PostgresDialect()).set_runs(
        "u1", "p", baseline=("job-1", "run-1"), candidate=("job-2", "run-2")
    )
    assert len(sent) == 2
    assert "baseline_job_id = 'job-1' AND baseline_run_id IS NULL" in sent[0]
    assert "candidate_job_id = 'job-2' AND candidate_run_id IS NULL" in sent[1]


def test_what_cannot_be_read_is_not_a_change_and_is_said(world):
    upgrade, _ = _start(world, {UNDERWRITING: _pin()})
    for job in world.jobs.jobs:
        world.jobs.finish(job)
    world.world.unread[UNDERWRITING] = Now(readable=False)  # the registry or the golden set did not answer
    item = world.svc.read(ORG, upgrade.upgrade_id)["items"][0]
    assert item["state"] == "to_review" and item["unread"] is True  # not "outdated"
    world.world.unread.clear()
    assert world.svc.read(ORG, upgrade.upgrade_id)["items"][0]["unread"] is False


def test_a_failure_to_answer_is_told_from_an_alias_that_is_not_there():
    from lighthouse_poc.api.model_upgrades import _missing
    from lighthouse_poc.exceptions import PromptRegistryError

    gone = PromptRegistryError("Could not load p@champion")
    gone.__cause__ = RuntimeError("NOT_FOUND: Alias champion not found for prompt p.")
    silent = PromptRegistryError("Could not load p@champion")
    silent.__cause__ = TimeoutError("read timed out")
    assert _missing(gone) and not _missing(silent)


def test_cancelling_after_a_lost_start_stops_only_what_this_start_made(world):
    """An evaluation the person already had open with the very same request is shared and is not the upgrade's to stop."""
    world.jobs.open_same = {"medium": "job-own"}
    world.jobs.jobs["job-own"] = Job(job_id="job-own", kind="eval.run", status=JobStatus.RUNNING)
    world.store.fail_create = True
    with pytest.raises(RuntimeError):
        _start(world, {UNDERWRITING: _pin()})
    assert "job-own" not in world.jobs.stopped and world.jobs.stopped == ["job-2"]  # the replacement's, made here
    world.store.fail_create = False
    upgrade, _ = _start(world, {UNDERWRITING: _pin()})
    assert any(
        "stops too" in line for line in world.svc.impact(ORG, upgrade.upgrade_id).effects
    )  # said before cancelling


def test_an_upgrade_has_all_its_prompts_or_none_and_is_not_left_open_without_them():
    from lighthouse_poc.platform.dialect import PostgresDialect
    from lighthouse_poc.platform.model_upgrades import UpgradeStore

    sent: list[str] = []

    def execute(sql):
        sent.append(sql)
        if "model_upgrade_item" in sql and sql.startswith("INSERT"):
            raise RuntimeError("the database refused")

    store = UpgradeStore(lambda sql: [{"upgrade_id": "u1"}], execute, lambda t: f"c.m.{t}", PostgresDialect())
    at = datetime(2026, 12, 24, tzinfo=timezone.utc)
    items = [Item("u1", f"ws.s.p{n}", "3", baseline_job_id="a", candidate_job_id="b") for n in range(3)]
    with pytest.raises(RuntimeError):
        store.create(Upgrade("u1", ORG, "medium", "alt-next", "open", "person-1", at), items)
    item_inserts = [s for s in sent if s.startswith("INSERT") and "model_upgrade_item" in s]
    assert len(item_inserts) == 1 and item_inserts[0].count("'ws.s.p") == 3  # all prompts in one statement
    assert sent[-1].startswith("UPDATE") and "'cancelled'" in sent[-1]  # and the upgrade is closed, not left open


def test_the_list_reads_the_items_of_a_page_once_and_their_jobs_once(world):
    for n in range(3):
        world.world.models[f"m{n}"] = ("chat", "approved", "qwen")
        world.svc.start(WHO, ORG, f"m{n}", "alt-next", {f"ws.s.p{n}": _pin()}, new_id=lambda n=n: f"list{n}")
    rows, _ = world.svc.listed(ORG, None, 10, 0)
    world.store.item_reads, world.jobs.state_reads = 0, 0
    counts = world.svc.counts(ORG, rows)
    assert world.store.item_reads == 1 and world.jobs.state_reads == 1  # not two statements for every row
    assert all(c == {"evaluating": 1} for c in counts.values()) and len(counts) == 3


# ------------------------------------------------------------------ the routes that succeed
class FakeScope:
    """What ``scope_of`` gives a person: the prompts shared with them (ADR-043)."""

    def __init__(self, sees, works=None):
        self._sees, self._works = set(sees), set(sees if works is None else works)

    def sees_prompt(self, name):
        return name in self._sees

    def works_on_prompt(self, name):
        return name in self._works


def _live_routes(monkeypatch, sees=(UNDERWRITING, CLAIMS), works=None):
    """The real routes over in-memory store and jobs: a person who sees the prompts in ``sees``."""
    from lighthouse_poc.api import model_upgrades
    from lighthouse_poc.jobs.model import Enqueued
    from test_model_register import Fixture

    fixture = Fixture(monkeypatch, mode="warn")
    store, jobs, w = MemoryStore(), MemoryJobs(), World()
    monkeypatch.setattr(model_upgrades, "UpgradeStore", lambda *a, **k: store)
    monkeypatch.setattr(model_upgrades, "catalog_entries", lambda profile: [])
    kind = type(fixture.services)
    monkeypatch.setattr(
        kind,
        "start_evaluations",
        lambda self, who, payloads: [
            Enqueued(Job(job_id=i, kind="eval.run"), made) for i, made in jobs.start(who, payloads)
        ],
    )
    fake_jobs = type(
        "J",
        (),
        {
            "room": lambda s, r, k: jobs.room(r, k),
            "states": lambda s, ids: jobs.states(ids),
            "stop_started_for": lambda s, i: jobs.stop(i),
        },
    )()
    monkeypatch.setattr(kind, "job_service", property(lambda self: fake_jobs))
    monkeypatch.setattr(model_upgrades, "scope_of", lambda request: FakeScope(sees, works))
    monkeypatch.setattr(
        model_upgrades,
        "model_dependents",
        lambda services, log: type("D", (), {"of": lambda s, k: type("F", (), {"rows": []})()})(),
    )
    context = w.context()
    monkeypatch.setattr(
        model_upgrades,
        "Context",
        lambda **k: dataclasses.replace(
            context, agents=k["agents"], current=k["current"], catalog=lambda: CatalogFacts(w.models)
        ),
    )
    fixture.application.state.own_prompt = lambda *a, **k: None
    fixture.application.state.checked_golden_set = lambda *a, **k: (None, 12)
    pins = {UNDERWRITING: _pin(), CLAIMS: _pin("5", "claim_settlement_review")}
    fixture.published = {n: p.prompt_version for n, p in pins.items()}  # what the registry says now; a test changes it
    registry = type("R", (), {"published_template": lambda self, n: (fixture.published[n], None)})()
    catalog = type(
        "C",
        (),
        {
            "eval_records": lambda self, p, d: (d, [{"inputs": {"a": 1}}]),
            "eval_options": lambda self, p: {
                "spec": {"name": pins[p].use_case_id, "scorer_version": pins[p].scorer_version}
            },
        },
    )()
    monkeypatch.setattr(kind, "registry_service", property(lambda self: registry))
    monkeypatch.setattr(fixture.services, "catalog", catalog)
    return fixture, store, jobs


def _start_over_http(fixture, prompts=(UNDERWRITING, CLAIMS)):
    return fixture.person("ap-admin").post(
        PATH, {"model_key": "medium", "replacement_key": "alt-next", "prompts": list(prompts)}
    )


def test_start_read_list_evaluate_cancel_and_impact_work_through_the_routes(monkeypatch):
    fixture, store, jobs = _live_routes(monkeypatch)
    started = _start_over_http(fixture)
    assert started.status_code == 202 and len(started.json()["jobs"]) == 2
    upgrade_id = started.json()["upgrade_id"]
    person = fixture.person("ap-admin")
    page = person.get(f"{PATH}/{upgrade_id}").json()
    assert page["status"] == "open" and {i["prompt_name"] for i in page["items"]} == {UNDERWRITING, CLAIMS}
    assert all(i["state"] == "evaluating" and i["prompt_hidden"] is False for i in page["items"])
    listed = person.get(PATH).json()
    assert listed["total"] == 1 and listed["upgrades"][0]["prompts"] == {"evaluating": 2}
    assert person.get(f"{PATH}/{upgrade_id}/impact").json()["blockers"] == []
    for job in jobs.jobs:
        jobs.finish(job, run=f"run-{job}")
    done = person.get(f"{PATH}/{upgrade_id}").json()
    assert {i["state"] for i in done["items"]} == {"to_review"} and all(i["baseline"]["run_id"] for i in done["items"])
    again = person.post(f"{PATH}/{upgrade_id}/items/{UNDERWRITING}/evaluate", {})
    assert (
        again.status_code == 202
        and {i["prompt_name"]: i["state"] for i in again.json()["items"]}[UNDERWRITING] == "evaluating"
    )
    running = person.post(f"{PATH}/{upgrade_id}/items/{UNDERWRITING}/evaluate", {})  # still running
    assert running.status_code == 409 and running.json()["detail"]["code"] == "model_upgrade_conflict"
    cancelled = person.post(f"{PATH}/{upgrade_id}/cancel", {})
    assert cancelled.status_code == 200 and cancelled.json()["status"] == "cancelled"
    assert (
        person.get(f"{PATH}?status=cancelled").json()["total"] == 1
        and person.get(f"{PATH}?status=open").json()["total"] == 0
    )


@pytest.mark.parametrize(
    ("who", "sees"), [("ap-viewer", (CLAIMS,)), ("ap-developer", (CLAIMS,)), ("ap-admin", (UNDERWRITING, CLAIMS))]
)
def test_a_prompt_that_is_not_shared_with_the_person_is_counted_but_never_named(monkeypatch, who, sees):
    """ADR-043, as GET .../dependents does it (#225): the viewer, the developer and the owner each see what is theirs."""
    fixture, store, jobs = _live_routes(monkeypatch, sees=sees)
    upgrade_id = _start_over_http(fixture).json()["upgrade_id"]
    for job in jobs.jobs:
        jobs.finish(job, run=f"run-{job}")
    page = fixture.person(who).get(f"{PATH}/{upgrade_id}").json()
    assert len(page["items"]) == 2  # the count is honest
    hidden = [i for i in page["items"] if i["prompt_hidden"]]
    assert len(hidden) == 2 - len(sees)
    for item in hidden:
        assert item["prompt_name"] == "" and item["prompt_version"] is None and item["dataset"] is None
        assert (
            item["baseline"] is None
            and item["candidate"] is None
            and item["agents"] == []
            and item["can"]["evaluate"] is False
        )
        assert item["state"] == "to_review"
    text = str(page)
    assert (UNDERWRITING in text) == (UNDERWRITING in sees) and (CLAIMS in text) == (CLAIMS in sees)
    for shown in (i for i in page["items"] if not i["prompt_hidden"]):
        assert shown["baseline"]["run_id"] and shown["prompt_version"]


def test_notices_that_cannot_be_read_stop_a_start_and_queue_nothing(monkeypatch):
    fixture, store, jobs = _live_routes(monkeypatch)

    def broken(strict=False):
        raise RuntimeError("the table did not answer")

    live = type("N", (), {"refresh": staticmethod(broken), "get": staticmethod(lambda: {})})()
    monkeypatch.setattr(fixture.services, "profile", dataclasses.replace(fixture.services.profile, notices=live))
    with pytest.raises(Exception, match="notices could not be read"):
        _start_over_http(fixture)
    assert jobs.jobs == {} and store.upgrades == {}


def test_a_person_who_may_only_read_a_prompt_is_not_offered_its_evaluation(monkeypatch):
    fixture, store, jobs = _live_routes(monkeypatch, sees=(UNDERWRITING, CLAIMS), works=(CLAIMS,))
    upgrade_id = _start_over_http(fixture).json()["upgrade_id"]
    for job in jobs.jobs:
        jobs.finish(job, run=f"run-{job}")
    page = fixture.person("ap-viewer").get(f"{PATH}/{upgrade_id}").json()
    can = {i["prompt_name"]: i["can"]["evaluate"] for i in page["items"]}
    assert can == {UNDERWRITING: False, CLAIMS: True}  # the route would refuse the first: the page does not offer it


def test_a_prompt_name_of_any_length_is_not_taken(monkeypatch):
    fixture, store, jobs = _live_routes(monkeypatch)
    body = {"model_key": "medium", "replacement_key": "alt-next", "prompts": ["x" * 301]}
    assert fixture.person("ap-admin").post(PATH, body).status_code == 422
    assert fixture.person("ap-admin").post(PATH, {**body, "prompts": [""]}).status_code == 422
    assert jobs.jobs == {} and store.upgrades == {}


def test_every_refusal_of_an_upgrade_is_answered_by_a_handler_and_none_escapes_to_the_server_log(caplog):
    """Found in review: UpgradeNoRoom was missing from the handlers, so the server logged an error with a traceback."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from lighthouse_poc.api.errors import install_error_handlers
    from lighthouse_poc.api.model_upgrades import install_refusal_handlers

    app = FastAPI()
    install_error_handlers(app, logging.getLogger("t.api"))
    install_refusal_handlers(app, logging.getLogger("t.api"))

    def raiser(exc):
        def route():
            raise exc

        return route

    for name, exc in (
        ("conflict", UpgradeConflict("x")),
        ("closed", UpgradeClosed("x")),
        ("noroom", UpgradeNoRoom(2, 3)),
    ):
        app.get(f"/{name}")(raiser(exc))
    client = TestClient(app)  # an exception that escapes the handlers reaches the test
    with caplog.at_level(logging.INFO):
        codes = {n: client.get(f"/{n}").json()["detail"]["code"] for n in ("conflict", "closed", "noroom")}
    assert codes == {
        "conflict": "model_upgrade_conflict",
        "closed": "model_upgrade_closed",
        "noroom": "model_upgrade_no_room",
    }
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]


def test_an_item_evaluated_again_on_a_version_published_a_moment_ago_is_not_outdated(monkeypatch):
    """Found in review: the page kept the published version for 30 s, so a fresh evaluation could show as outdated."""
    fixture, store, jobs = _live_routes(monkeypatch)
    person = fixture.person("ap-admin")
    upgrade_id = _start_over_http(fixture, (UNDERWRITING,)).json()["upgrade_id"]
    for job in list(jobs.jobs):
        jobs.finish(job, run=f"run-{job}")
    assert person.get(f"{PATH}/{upgrade_id}").json()["items"][0]["state"] == "to_review"  # reads, and keeps, version 3
    fixture.published[UNDERWRITING] = "9"  # a new version is published just after
    again = person.post(f"{PATH}/{upgrade_id}/items/{UNDERWRITING}/evaluate", {})
    assert again.status_code == 202
    for job in list(jobs.jobs)[-2:]:
        jobs.finish(job, run=f"run-{job}")
    item = person.get(f"{PATH}/{upgrade_id}").json()["items"][0]
    assert (
        item["prompt_version"] == "9" and item["state"] == "to_review"
    )  # not "outdated" on the version it was just run on


def test_the_package_lists_every_public_name_once_and_each_exists():
    import lighthouse_poc.platform.model_upgrades as package

    assert len(package.__all__) == len(set(package.__all__))
    assert all(hasattr(package, name) for name in package.__all__)
