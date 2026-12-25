"""The decision on a prompt's model, the switch of its agents and the way back (MM5): stored on the item and never on the
prompt, the same evidence checks as a release, every agent or none, two at once, and a rollback that refuses with a reason."""

from __future__ import annotations

import dataclasses
import threading

import pytest
from test_model_upgrades import CLAIMS, LOG, ORG, UNDERWRITING, WHO, World, MemoryJobs, MemoryStore, _pin

from lighthouse_poc.jobs.model import JobStatus
from lighthouse_poc.platform.model_upgrades import (
    AgentRef,
    EvidenceRefused,
    ModelUpgrades,
    UpgradeClosed,
    UpgradeDecisions,
    UpgradeInvalid,
    UpgradeNotFound,
    UpgradeNotReady,
)


class DecisionStore(MemoryStore):
    """MemoryStore with the writes of MM5; the statements it hands out are applied by ``FakeAgents.run`` (one list, as the
    real store runs it)."""

    def __init__(self):
        super().__init__()
        self.pending: dict[str, tuple] = {}

    def set_decision(
        self, upgrade_id, prompt, decision, by, rationale, self_approved, at=None, expect_candidate_job=None
    ):
        old = self.items[(upgrade_id, prompt)]
        if old.switched_at is None and expect_candidate_job in (None, old.candidate_job_id):
            self.items[(upgrade_id, prompt)] = dataclasses.replace(
                old, decision=decision, decided_by=by, rationale=rationale, self_approved=self_approved
            )

    def switched(self, upgrade_id, prompt, agents, by, at):
        token = f"item-switched-{len(self.pending)}"
        self.pending[token] = ("switched", upgrade_id, prompt, tuple(agents), by, at)
        return token

    def rolled_back(self, upgrade_id, prompt, by, at):
        token = f"item-rolled-back-{len(self.pending)}"
        self.pending[token] = ("rolled_back", upgrade_id, prompt, by, at)
        return token

    def apply(self, token):
        kind, upgrade_id, prompt, *rest = self.pending[token]
        old = self.items[(upgrade_id, prompt)]
        if kind == "switched" and old.switched_at is None:
            agents, by, at = rest
            self.items[(upgrade_id, prompt)] = dataclasses.replace(old, switched_at=at, switched_by=by, agents=agents)
        if kind == "rolled_back" and old.switched_at and old.rolled_back_at is None:
            by, at = rest
            self.items[(upgrade_id, prompt)] = dataclasses.replace(old, rolled_back_at=at, rolled_back_by=by)


class FakeAgents:
    """The organization's agents; a new version is a dict entry. ``run`` applies a list of statements all or none."""

    def __init__(self, store: DecisionStore, default_chat="medium"):
        self.store, self.default_chat = store, default_chat
        self.agents: dict[str, dict] = {}
        self.history: list[tuple] = []
        self.fail_run = False
        self.saved_for: list[str] = []
        self.runs = 0

    def add(self, agent_id, prompt, model, version=1, org=ORG, retired=False):
        self.agents[agent_id] = dict(
            prompt=prompt, model=model, version=version, org=org, retired=retired, name=agent_id.title()
        )

    def ref(self, agent_id) -> AgentRef:
        a = self.agents[agent_id]
        return AgentRef(agent_id, a["name"], a["model"], a["version"], a["retired"], a["org"])

    def running_on(self, org_id, prompt_name, model_key):
        return [
            self.ref(i)
            for i, a in self.agents.items()
            if a["org"] == org_id
            and a["prompt"] == prompt_name
            and not a["retired"]
            and (a["model"] or self.default_chat) == model_key
        ]

    def default_model(self):
        return self.default_chat

    def get(self, agent_id):
        return self.ref(agent_id) if agent_id in self.agents else None

    def new_versions(self, refs, models, actor):
        made = {r.agent_id: self.agents[r.agent_id]["version"] + 1 for r in refs}
        return [f"agent:{r.agent_id}:{models[r.agent_id]}:{made[r.agent_id]}" for r in refs], made

    def run(self, statements):
        self.runs += 1
        if self.fail_run:  # the database refuses: nothing of the list is applied
            raise RuntimeError("the write failed")
        for sql in statements:
            if sql.startswith("agent:"):
                _, agent_id, model, version = sql.split(":")
                self.agents[agent_id].update(model=None if model == "None" else model, version=int(version))
                self.history.append((agent_id, model, int(version)))
            else:
                self.store.apply(sql)

    def saved(self, agent_ids, actor):
        self.saved_for += list(agent_ids)


class FakeEvidence:
    def __init__(self):
        self.calls: list[tuple] = []
        self.failing: list[str] = []

    def check(self, prompt_name, version, run_id, decision):
        if decision not in (
            "approved",
            "rejected",
        ):  # the real service refuses anything else (approval.APPROVE, REJECT)
            raise ValueError("decision must be approved or rejected")
        self.calls.append((prompt_name, version, run_id, decision))
        checks = [
            ("eval_run", True, "run created by lighthouse eval"),
            ("same_prompt", True, f"run evaluated {version}"),
        ]
        return checks + [(name, False, f"{name} failed") for name in self.failing]


@pytest.fixture
def mm5():
    store, jobs, world = DecisionStore(), MemoryJobs(), World()
    upgrades = ModelUpgrades(store, jobs, world.context(), LOG)
    agents, evidence = FakeAgents(store), FakeEvidence()
    retired: set[str] = set()
    decisions = UpgradeDecisions(upgrades, store, agents, evidence, lambda key: key in retired, LOG)
    ns = type("W", (), {})()
    ns.store, ns.jobs, ns.world, ns.upgrades, ns.agents, ns.evidence, ns.retired, ns.decisions = (
        store, jobs, world, upgrades, agents, evidence, retired, decisions,
    )  # fmt: skip
    return ns


def _started(m, prompts=None):
    pins = prompts or {UNDERWRITING: _pin(), CLAIMS: _pin("5", "claim_settlement_review")}
    upgrade, items = m.upgrades.start(WHO, ORG, "medium", "alt-next", pins, new_id=lambda: "u1")
    for job in list(m.jobs.jobs):
        m.jobs.finish(job, run=f"run-{job}")
    return upgrade


def _decide(m, prompt=UNDERWRITING, decision="approved", reason="The answers are as good.", by="reviewer-1", own=False):
    return m.decisions.decide(ORG, "u1", prompt, decision, reason, by, own)


def _allowed(agent):  # a person who may edit every agent
    return None


# ------------------------------------------------------------------ the decision
def test_a_decision_is_stored_on_the_item_with_its_reason_and_never_on_the_prompt(mm5):
    _started(mm5)
    view = _decide(mm5, own=True)
    item = mm5.store.items[("u1", UNDERWRITING)]
    assert (item.decision, item.decided_by, item.rationale, item.self_approved) == (
        "approved",
        "reviewer-1",
        "The answers are as good.",
        True,
    )
    assert view.state == "approved"
    assert mm5.evidence.calls == [
        (UNDERWRITING, "3", "run-job-2", "approved")
    ]  # the candidate run, as a release would be checked
    _decide(mm5, CLAIMS, "rejected", "It loses cases.")
    assert mm5.evidence.calls[-1][3] == "rejected" and mm5.store.items[("u1", CLAIMS)].decision == "rejected"
    assert mm5.agents.history == [] and mm5.agents.runs == 0  # a decision changes no agent


def test_a_decision_needs_a_reason_and_a_known_answer(mm5):
    _started(mm5)
    for reason in ("", "ok", "   a   "):
        with pytest.raises(UpgradeInvalid) as caught:
            _decide(mm5, reason=reason)
        assert "rationale" in caught.value.fields
    with pytest.raises(UpgradeInvalid) as caught:
        _decide(mm5, decision="maybe")
    assert "decision" in caught.value.fields and mm5.store.items[("u1", UNDERWRITING)].decision is None


def test_an_approval_needs_the_evidence_of_a_release_and_says_which_checks_failed(mm5):
    _started(mm5)
    mm5.evidence.failing = ["whole_dataset", "judges_complete"]
    with pytest.raises(EvidenceRefused) as caught:
        _decide(mm5)
    assert caught.value.failed == ["whole_dataset: whole_dataset failed", "judges_complete: judges_complete failed"]
    assert "whole_dataset" in caught.value.notice_message and mm5.store.items[("u1", UNDERWRITING)].decision is None


@pytest.mark.parametrize("which", ["evaluating", "failed", "outdated"])
def test_a_decision_is_refused_while_the_item_is_evaluating_failed_or_outdated(mm5, which):
    _started(mm5)
    jobs = mm5.jobs
    if which == "evaluating":
        for job in jobs.jobs:
            jobs.jobs[job] = dataclasses.replace(jobs.jobs[job], status=JobStatus.RUNNING)
    elif which == "failed":
        jobs.finish("job-2", status=JobStatus.FAILED)
        mm5.store.items[("u1", UNDERWRITING)] = dataclasses.replace(
            mm5.store.items[("u1", UNDERWRITING)], candidate_run_id=None
        )
    else:
        mm5.world.published[UNDERWRITING] = "4"
    with pytest.raises(UpgradeNotReady) as caught:
        _decide(mm5)
    assert caught.value.notice_message and mm5.evidence.calls == []  # not even the evidence is looked at


def test_a_decision_on_another_organizations_upgrade_or_a_closed_one_is_refused(mm5):
    _started(mm5)
    with pytest.raises(UpgradeNotFound):
        mm5.decisions.decide("org-b", "u1", UNDERWRITING, "approved", "Fine by me.", "x", False)
    with pytest.raises(UpgradeNotFound):
        mm5.decisions.decide(ORG, "u1", "ws.s.not_in_it", "approved", "Fine by me.", "x", False)
    mm5.upgrades.cancel(ORG, "u1", "p")
    with pytest.raises(UpgradeClosed):
        _decide(mm5)


# ------------------------------------------------------------------ the switch
def test_a_switch_needs_an_approved_item_and_gives_each_agent_of_the_prompt_a_new_version(mm5):
    _started(mm5)
    mm5.agents.add("copilot", UNDERWRITING, "medium", 3)
    mm5.agents.add("follower", UNDERWRITING, None, 1)  # no model of its own: follows the app's default, which is medium
    mm5.agents.add("elsewhere", UNDERWRITING, "small", 2)  # another model: untouched
    mm5.agents.add("other_prompt", CLAIMS, "medium", 1)  # another prompt: untouched
    mm5.agents.add("theirs", UNDERWRITING, "medium", 1, org="org-b")  # another organization's: untouched
    mm5.agents.add("gone", UNDERWRITING, "medium", 1, retired=True)  # retired: untouched
    with pytest.raises(UpgradeNotReady):
        mm5.decisions.switch(ORG, "u1", UNDERWRITING, "dev-1", _allowed)  # not approved yet
    _decide(mm5)
    changed = mm5.decisions.switch(ORG, "u1", UNDERWRITING, "dev-1", _allowed)
    assert sorted(a.agent_id for a in changed) == ["copilot", "follower"]
    assert mm5.agents.agents["copilot"]["model"] == "alt-next" and mm5.agents.agents["copilot"]["version"] == 4
    assert mm5.agents.agents["follower"]["model"] == "alt-next" and mm5.agents.agents["follower"]["version"] == 2
    assert {k: v["model"] for k, v in mm5.agents.agents.items() if k in ("elsewhere", "other_prompt", "theirs", "gone")} == {
        "elsewhere": "small", "other_prompt": "medium", "theirs": "medium", "gone": "medium",
    }  # fmt: skip
    item = mm5.store.items[("u1", UNDERWRITING)]
    assert item.switched_at and item.switched_by == "dev-1"
    assert {r["agent_id"]: (r["previous_model"], r["version"]) for r in item.agents} == {
        "copilot": ("medium", 4),
        "follower": (None, 2),
    }
    assert sorted(mm5.agents.saved_for) == ["copilot", "follower"]  # what follows an edited agent
    with pytest.raises(UpgradeNotReady):  # once only
        mm5.decisions.switch(ORG, "u1", UNDERWRITING, "dev-1", _allowed)


def test_a_person_who_may_not_edit_one_agent_switches_none_of_them(mm5):
    """A reviewer decides but cannot switch: the refusal of one agent stops the whole step."""
    _started(mm5)
    mm5.agents.add("a", UNDERWRITING, "medium")
    mm5.agents.add("b", UNDERWRITING, "medium")
    _decide(mm5)

    def only_a(agent):
        if agent.agent_id == "b":
            raise PermissionError("agent.edit")

    with pytest.raises(PermissionError):
        mm5.decisions.switch(ORG, "u1", UNDERWRITING, "reviewer-1", only_a)
    assert mm5.agents.history == [] and mm5.store.items[("u1", UNDERWRITING)].switched_at is None
    assert mm5.agents.runs == 0


def test_a_failed_write_changes_no_agent_and_leaves_the_item_approved(mm5):
    _started(mm5)
    mm5.agents.add("a", UNDERWRITING, "medium")
    mm5.agents.add("b", UNDERWRITING, "medium")
    _decide(mm5)
    mm5.agents.fail_run = True
    with pytest.raises(RuntimeError):
        mm5.decisions.switch(ORG, "u1", UNDERWRITING, "dev-1", _allowed)
    assert mm5.agents.history == [] and mm5.store.items[("u1", UNDERWRITING)].switched_at is None
    mm5.agents.fail_run = False
    assert len(mm5.decisions.switch(ORG, "u1", UNDERWRITING, "dev-1", _allowed)) == 2  # and it can be done again


def test_two_people_switching_at_once_switch_once(mm5):
    _started(mm5)
    mm5.agents.add("a", UNDERWRITING, "medium")
    _decide(mm5)
    outcomes: list = []

    def go(n):
        try:
            outcomes.append(len(mm5.decisions.switch(ORG, "u1", UNDERWRITING, f"dev-{n}", _allowed)))
        except UpgradeNotReady:
            outcomes.append("refused")

    threads = [threading.Thread(target=go, args=(n,)) for n in range(4)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(map(str, outcomes)) == ["1", "refused", "refused", "refused"]
    assert mm5.agents.agents["a"]["version"] == 2 and len(mm5.agents.history) == 1  # one new version, not four


def test_an_agent_changed_by_hand_after_the_evaluation_is_not_switched_to_a_model_it_left(mm5):
    _started(mm5)
    mm5.agents.add("a", UNDERWRITING, "medium")
    _decide(mm5)
    mm5.agents.agents["a"]["model"] = "small"  # somebody gave it another model after the evaluation
    changed = mm5.decisions.switch(ORG, "u1", UNDERWRITING, "dev-1", _allowed)
    assert changed == [] and mm5.agents.agents["a"]["model"] == "small"
    assert mm5.store.items[("u1", UNDERWRITING)].switched_at  # nothing was left to switch: the item records it


def test_the_upgrade_is_done_when_every_item_is_switched_or_rejected(mm5):
    _started(mm5)
    mm5.agents.add("a", UNDERWRITING, "medium")
    _decide(mm5, UNDERWRITING)
    _decide(mm5, CLAIMS, "rejected", "It loses cases.")
    assert mm5.store.upgrades["u1"].status == "open"  # one is approved, not switched
    mm5.decisions.switch(ORG, "u1", UNDERWRITING, "dev-1", _allowed)
    assert mm5.store.upgrades["u1"].status == "done" and mm5.store.upgrades["u1"].closed_by == "dev-1"


def test_the_switch_impact_names_the_agents_and_says_when_nothing_can_be_switched(mm5):
    _started(mm5)
    assert mm5.decisions.switch_impact(ORG, "u1", UNDERWRITING).blockers  # not approved yet
    mm5.agents.add("copilot", UNDERWRITING, "medium")
    _decide(mm5)
    impact = mm5.decisions.switch_impact(ORG, "u1", UNDERWRITING)
    assert not impact.blockers and "1 agent" in impact.effects[0] and "Copilot" in impact.effects[0]
    assert "alt-next" in impact.effects[1] and "rollback" in impact.effects[1].lower()
    assert mm5.agents.runs == 0 and mm5.agents.history == []  # asking changes nothing
    mm5.agents.agents.clear()
    assert "No agent of this prompt runs on medium" in mm5.decisions.switch_impact(ORG, "u1", UNDERWRITING).effects[0]


# ------------------------------------------------------------------ the way back
def _switched(m):
    _started(m)
    m.agents.add("copilot", UNDERWRITING, "medium", 3)
    m.agents.add("follower", UNDERWRITING, None, 1)
    _decide(m)
    m.decisions.switch(ORG, "u1", UNDERWRITING, "dev-1", _allowed)


def test_a_rollback_gives_the_agents_their_earlier_model_as_one_more_version_each(mm5):
    _switched(mm5)
    back = mm5.decisions.rollback(ORG, "u1", UNDERWRITING, "dev-2", _allowed)
    assert sorted(a.agent_id for a in back) == ["copilot", "follower"]
    assert mm5.agents.agents["copilot"] == {**mm5.agents.agents["copilot"], "model": "medium", "version": 5}
    assert (
        mm5.agents.agents["follower"]["model"] is None and mm5.agents.agents["follower"]["version"] == 3
    )  # follows the default again
    item = mm5.store.items[("u1", UNDERWRITING)]
    assert item.rolled_back_at and item.rolled_back_by == "dev-2"
    assert mm5.upgrades.item_view(ORG, "u1", UNDERWRITING).state == "rolled_back"
    with pytest.raises(UpgradeNotReady):  # once only
        mm5.decisions.rollback(ORG, "u1", UNDERWRITING, "dev-2", _allowed)


def test_a_rollback_gives_the_old_model_to_an_agent_that_followed_a_default_that_was_moved_since(mm5):
    """Seen: the agent followed the default, the default was moved to the replacement, the rollback wrote "follows the
    default" and the agent went on answering with the replacement."""
    _switched(mm5)
    mm5.agents.default_chat = "alt-next"  # the app's default chat model moved to the replacement
    impact = mm5.decisions.rollback_impact(ORG, "u1", UNDERWRITING)
    assert "no longer medium" in str(impact.effects) and "Follower" in str(impact.effects).title()
    mm5.decisions.rollback(ORG, "u1", UNDERWRITING, "dev-2", _allowed)
    assert mm5.agents.agents["follower"]["model"] == "medium"  # its own model now, not the default
    assert mm5.agents.agents["copilot"]["model"] == "medium"


def test_a_rollback_keeps_following_the_default_while_the_default_still_is_the_old_model(mm5):
    _switched(mm5)
    assert "no longer" not in str(mm5.decisions.rollback_impact(ORG, "u1", UNDERWRITING).effects)
    mm5.decisions.rollback(ORG, "u1", UNDERWRITING, "dev-2", _allowed)
    assert mm5.agents.agents["follower"]["model"] is None


def test_a_rollback_is_refused_once_the_old_model_is_retired_or_an_agent_was_changed_by_hand(mm5):
    _switched(mm5)
    mm5.retired.add("medium")
    with pytest.raises(UpgradeNotReady) as caught:
        mm5.decisions.rollback(ORG, "u1", UNDERWRITING, "dev-2", _allowed)
    assert "medium is retired" in caught.value.notice_message
    mm5.retired.clear()
    mm5.agents.agents["copilot"]["version"] = 9  # somebody edited it after the switch
    with pytest.raises(UpgradeNotReady) as caught:
        mm5.decisions.rollback(ORG, "u1", UNDERWRITING, "dev-2", _allowed)
    assert "Copilot was changed after the switch" in caught.value.notice_message
    assert mm5.agents.agents["follower"]["model"] == "alt-next"  # nothing was rolled back, not even the untouched one


def test_a_rollback_leaves_alone_an_agent_that_was_retired_since(mm5):
    _switched(mm5)
    mm5.agents.agents["follower"]["retired"] = True
    back = mm5.decisions.rollback(ORG, "u1", UNDERWRITING, "dev-2", _allowed)
    assert [a.agent_id for a in back] == ["copilot"] and mm5.agents.agents["follower"]["model"] == "alt-next"


def test_a_rollback_needs_a_switch_and_checks_who_may_edit_each_agent(mm5):
    _started(mm5)
    mm5.agents.add("copilot", UNDERWRITING, "medium")
    with pytest.raises(UpgradeNotReady):
        mm5.decisions.rollback(ORG, "u1", UNDERWRITING, "dev-2", _allowed)  # never switched
    _decide(mm5)
    mm5.decisions.switch(ORG, "u1", UNDERWRITING, "dev-1", _allowed)

    def nobody(agent):
        raise PermissionError("agent.edit")

    with pytest.raises(PermissionError):
        mm5.decisions.rollback(ORG, "u1", UNDERWRITING, "reviewer-1", nobody)
    assert mm5.agents.agents["copilot"]["model"] == "alt-next"
    assert mm5.decisions.rollback_impact(ORG, "u1", UNDERWRITING).effects[0].startswith("1 agent")


def test_the_page_says_what_each_person_may_do_in_each_state(mm5):
    from lighthouse_poc.platform.model_upgrades import Allow

    _started(mm5)
    mm5.agents.add("copilot", UNDERWRITING, "medium")
    can = lambda allow=None: {i["prompt_name"]: i["can"] for i in mm5.upgrades.read(ORG, "u1", allow)["items"]}[
        UNDERWRITING
    ]  # noqa: E731
    assert can() == {"evaluate": True, "decide": True, "switch": False, "rollback": False}
    assert can(Allow(decide=False))["decide"] is False  # a person without the right is not offered it
    _decide(mm5)
    assert can() == {"evaluate": True, "decide": True, "switch": True, "rollback": False}
    assert can(Allow(switch=False))["switch"] is False
    mm5.decisions.switch(ORG, "u1", UNDERWRITING, "dev-1", _allowed)
    assert can() == {"evaluate": False, "decide": False, "switch": False, "rollback": True}
    assert [a["agent_id"] for a in mm5.upgrades.read(ORG, "u1")["items"][1]["agents"]] == ["copilot"]


# ------------------------------------------------------------------ review: what may have changed since the start
def _approved(m, **agents):
    _started(m)
    m.agents.add("copilot", UNDERWRITING, "medium", 3)
    _decide(m)


@pytest.mark.parametrize("what", ["retired", "notice", "not_offered", "notices_unreadable"])
def test_the_replacement_is_checked_again_for_the_switch_its_impact_and_an_approval(mm5, what):
    """MM-D9 holds when the upgrade starts and again when agents are moved: a model retired, given a notice or taken out
    of the register since is no place for live agents."""
    _approved(mm5)

    def go_wrong():
        if what == "retired":
            mm5.world.models["alt-next"] = ("chat", "retired", "qwen")
        elif what == "notice":
            mm5.world.notices.add("alt-next")
        elif what == "not_offered":
            mm5.world.not_offered.add("alt-next")
        else:

            def unreadable(key):
                raise RuntimeError("the table did not answer")

            mm5.upgrades._ctx = dataclasses.replace(mm5.upgrades._ctx, notice_now=unreadable)

    go_wrong()
    impact = mm5.decisions.switch_impact(ORG, "u1", UNDERWRITING)
    assert impact.blockers  # the impact says no for the same reason the switch does
    with pytest.raises(UpgradeNotReady):
        mm5.decisions.switch(ORG, "u1", UNDERWRITING, "dev-1", _allowed)
    assert mm5.agents.agents["copilot"]["model"] == "medium" and mm5.agents.runs == 0
    with pytest.raises(UpgradeNotReady):  # and an approval is refused too (a rejection is not)
        _decide(mm5, CLAIMS)
    assert _decide(mm5, CLAIMS, "rejected", "It loses cases.").state == "rejected"


def test_a_change_is_not_made_while_the_published_version_or_golden_set_cannot_be_read(mm5):
    from lighthouse_poc.platform.model_upgrades import Now

    _approved(mm5)
    mm5.world.unread[UNDERWRITING] = Now(readable=False)
    for call in (
        lambda: _decide(mm5),
        lambda: mm5.decisions.switch(ORG, "u1", UNDERWRITING, "dev-1", _allowed),
    ):
        with pytest.raises(UpgradeNotReady) as caught:
            call()
        assert "could not be read" in caught.value.notice_message
    assert mm5.decisions.switch_impact(ORG, "u1", UNDERWRITING).blockers
    assert mm5.agents.runs == 0


def test_an_evaluation_again_during_the_evidence_check_leaves_no_decision_on_the_new_pin(mm5):
    """Seen: the checks ran on version 3, the item was then on version 4 and carried the approval of version 3."""
    _started(mm5)
    key = ("u1", UNDERWRITING)
    check = mm5.evidence.check

    def evaluated_again_meanwhile(prompt, version, run_id, decision):
        found = check(prompt, version, run_id, decision)
        mm5.store.items[key] = dataclasses.replace(
            mm5.store.items[key], prompt_version="4", candidate_job_id="job-new", baseline_job_id="job-new0",
            baseline_run_id=None, candidate_run_id=None, decision=None,
        )  # fmt: skip
        return found

    mm5.evidence.check = evaluated_again_meanwhile
    with pytest.raises(UpgradeNotReady) as caught:
        _decide(mm5)
    assert "evaluated again" in caught.value.notice_message
    assert mm5.store.items[key].decision is None and mm5.store.items[key].prompt_version == "4"


class _Overlap:
    """Holds one call inside its slow step with an event and starts another call in a second thread. `overlapped` says
    whether the second call reached its own first write while the first was still held. With a shared lock it cannot:
    the second call only gets there after the release (the short wait below ends that wait; it never decides a result)."""

    def __init__(self):
        self.holding, self.release, self.other_ran = threading.Event(), threading.Event(), threading.Event()
        self.overlapped = False
        self.errors: list = []

    def hold(self):
        self.holding.set()
        self.release.wait(10)

    def other(self):
        self.overlapped = self.holding.is_set() and not self.release.is_set()
        self.other_ran.set()

    def run(self, slow, fast):
        def guarded(call):
            def go():
                try:
                    call()
                except Exception as e:  # a refusal after the release is fine; the order is what is tested
                    self.errors.append(e)

            return go

        first, second = threading.Thread(target=guarded(slow)), threading.Thread(target=guarded(fast))
        first.start()
        assert self.holding.wait(10)
        second.start()
        self.other_ran.wait(0.3)
        self.release.set()
        first.join(10)
        second.join(10)


def test_a_cancel_waits_for_a_switch_that_is_writing(mm5):
    _approved(mm5)
    overlap, run, close = _Overlap(), mm5.agents.run, mm5.store.close

    def slow_write(statements):
        overlap.hold()
        return run(statements)

    def close_seen(*args, **kwargs):
        overlap.other()
        return close(*args, **kwargs)

    mm5.agents.run, mm5.store.close = slow_write, close_seen
    overlap.run(
        lambda: mm5.decisions.switch(ORG, "u1", UNDERWRITING, "dev-1", _allowed),
        lambda: mm5.upgrades.cancel(ORG, "u1", "p"),
    )
    assert overlap.other_ran.is_set() and not overlap.overlapped


def test_an_evaluation_again_waits_for_a_decision_that_is_being_made(mm5):
    _started(mm5)
    overlap, check, start = _Overlap(), mm5.evidence.check, mm5.jobs.start

    def slow_check(*args):
        overlap.hold()
        return check(*args)

    def start_seen(*args, **kwargs):
        overlap.other()
        return start(*args, **kwargs)

    mm5.evidence.check, mm5.jobs.start = slow_check, start_seen
    overlap.run(lambda: _decide(mm5), lambda: mm5.upgrades.evaluate_again(WHO, ORG, "u1", UNDERWRITING, _pin()))
    assert overlap.other_ran.is_set() and not overlap.overlapped


def test_one_lock_serves_decisions_evaluations_again_and_cancel(mm5):
    assert mm5.decisions._changing is mm5.upgrades.changing
    _started(mm5)
    mm5.agents.add("copilot", UNDERWRITING, "medium", 3)
    _decide(mm5)
    mm5.upgrades.cancel(ORG, "u1", "p")  # a cancel first: the switch that follows is refused and changes nothing
    with pytest.raises(UpgradeNotReady):
        mm5.decisions.switch(ORG, "u1", UNDERWRITING, "dev-1", _allowed)
    assert mm5.agents.agents["copilot"]["model"] == "medium"


def test_a_cancel_says_that_prompts_already_switched_keep_the_replacement(mm5):
    _approved(mm5)
    mm5.decisions.switch(ORG, "u1", UNDERWRITING, "dev-1", _allowed)
    assert "already switched keep their agents on the replacement" in str(mm5.upgrades.impact(ORG, "u1").effects)


def test_a_rollback_does_not_wait_for_the_published_version_to_be_readable(mm5):
    from lighthouse_poc.platform.model_upgrades import Now

    _approved(mm5)
    mm5.decisions.switch(ORG, "u1", UNDERWRITING, "dev-1", _allowed)
    mm5.world.unread[UNDERWRITING] = Now(readable=False)
    assert not mm5.decisions.rollback_impact(ORG, "u1", UNDERWRITING).blockers
    assert mm5.decisions.rollback(ORG, "u1", UNDERWRITING, "dev-1", _allowed)
    assert mm5.agents.agents["copilot"]["model"] == "medium"


def test_a_rollback_impact_gives_the_answer_of_the_rollback_and_names_the_agents(mm5):
    _approved(mm5)
    mm5.agents.add("second", UNDERWRITING, "medium", 1)
    mm5.decisions.switch(ORG, "u1", UNDERWRITING, "dev-1", _allowed)
    impact = mm5.decisions.rollback_impact(ORG, "u1", UNDERWRITING)
    assert not impact.blockers and "Copilot" in str(impact.effects).title() and "Second" in str(impact.effects).title()
    mm5.agents.agents["second"]["version"] += 1  # changed by hand
    mm5.agents.agents["second"]["model"] = "small"
    impact = mm5.decisions.rollback_impact(ORG, "u1", UNDERWRITING)
    assert impact.blockers and "Second" in str(impact.blockers)
    with pytest.raises(UpgradeNotReady):  # the same answer as the rollback
        mm5.decisions.rollback(ORG, "u1", UNDERWRITING, "dev-1", _allowed)
    mm5.agents.agents["second"].update(version=2, model="alt-next", retired=True)  # retired since: skipped, and said so
    impact = mm5.decisions.rollback_impact(ORG, "u1", UNDERWRITING)
    assert not impact.blockers and "retired" in str(impact.effects)
    assert [a.agent_id for a in mm5.decisions.rollback(ORG, "u1", UNDERWRITING, "dev-1", _allowed)] == ["copilot"]


def test_a_failure_to_close_the_upgrade_does_not_fail_a_switch_that_changed_the_agents(mm5):
    _approved(mm5)
    _decide(mm5, CLAIMS, "rejected", "It loses cases.")

    def refuse(*args, **kwargs):
        raise RuntimeError("the database refused")

    mm5.store.close = refuse
    mm5.decisions.switch(ORG, "u1", UNDERWRITING, "dev-1", _allowed)  # does not raise
    assert mm5.agents.agents["copilot"]["model"] == "alt-next"
    assert mm5.store.upgrades["u1"].status == "open"
    del mm5.store.close  # the next read closes it
    page = mm5.upgrades.read(ORG, "u1")
    assert page["status"] == "done"


def test_the_agents_of_an_item_keep_their_shape_after_a_switch_and_add_what_a_rollback_needs(mm5):
    _approved(mm5)
    before = mm5.upgrades.read(ORG, "u1")["items"][0]["agents"]
    assert set(before[0]) >= {"agent_id", "name", "model_key"}
    mm5.decisions.switch(ORG, "u1", UNDERWRITING, "dev-1", _allowed)
    after = [i for i in mm5.upgrades.read(ORG, "u1")["items"] if i["prompt_name"] == UNDERWRITING][0]["agents"]
    assert set(after[0]) >= {"agent_id", "name", "model_key", "previous_model", "from_version", "version"}
    assert after[0]["agent_id"] == "copilot" and after[0]["model_key"] == "medium"
