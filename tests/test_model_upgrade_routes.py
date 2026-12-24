"""The routes of MM5: decide a prompt's replacement model, switch its agents, roll back. Over the real routes with an
in-memory store, agents and evidence: who may do which step (reviewers decide, only people who may edit the agents switch),
what a refusal looks like, and that nothing changes for a refused request."""

from __future__ import annotations

import pytest
from test_model_upgrade_decisions import DecisionStore, FakeAgents, FakeEvidence
from test_model_upgrades import CLAIMS, PATH, UNDERWRITING, _live_routes, _start_over_http


AP = "agenticplatform"  # the organization of the Platform Team personas


def _world(monkeypatch, **kw):
    from lighthouse_poc.api import model_upgrades

    fixture, store, jobs = _live_routes(monkeypatch, **kw)
    decisions = DecisionStore()
    decisions.upgrades, decisions.items = store.upgrades, store.items  # one world for reads and for decisions
    agents, evidence = FakeAgents(decisions), FakeEvidence()
    agents.add("a1", UNDERWRITING, "medium", org=AP)
    agents.add("a2", UNDERWRITING, "other", org=AP)
    monkeypatch.setattr(model_upgrades, "UpgradeStore", lambda *a, **k: decisions)
    monkeypatch.setattr(model_upgrades, "AgentsAdapter", lambda services, default, writer: agents)
    monkeypatch.setattr(model_upgrades, "EvidenceAdapter", lambda services: evidence)
    kind = type(fixture.services)
    registry = type(
        "R",
        (),
        {
            "published_template": lambda self, n: (fixture.published[n], None),
            "version_tags": lambda self, n, v: {},
        },
    )()
    monkeypatch.setattr(kind, "registry_service", property(lambda self: registry))
    upgrade_id = _start_over_http(fixture).json()["upgrade_id"]
    for job in jobs.jobs:
        jobs.finish(job, run=f"run-{job}")
    return fixture, agents, evidence, upgrade_id


ITEM = f"{PATH}/{{}}/items/{UNDERWRITING}"
GOOD = {"decision": "approved", "rationale": "Better on the golden set and the same on the gates."}


def _item(page, prompt=UNDERWRITING):
    return next(i for i in page["items"] if i["prompt_name"] == prompt)


def test_approve_switch_and_roll_back_through_the_routes(monkeypatch):
    fixture, agents, evidence, uid = _world(monkeypatch)
    admin, base = fixture.person("ap-admin"), ITEM.format("x")
    base = ITEM.format(uid)
    decided = admin.post(f"{base}/decision", GOOD)
    assert decided.status_code == 200
    item = _item(decided.json())
    assert item["state"] == "approved" and item["decision"] == "approved" and item["can"]["switch"]
    assert evidence.calls[-1][3] == "approved"
    assert agents.agents["a1"]["model"] == "medium"  # nothing changed by deciding
    impact = admin.get(f"{base}/switch/impact").json()
    assert impact["blockers"] == [] and "A1" in str(impact["effects"])
    switched = admin.post(f"{base}/switch", {})
    assert switched.status_code == 200 and _item(switched.json())["state"] == "switched"
    assert agents.agents["a1"]["model"] == "alt-next" and agents.agents["a2"]["model"] == "other"
    assert admin.post(f"{base}/switch", {}).status_code == 409  # again: not ready
    assert admin.get(f"{base}/rollback/impact").json()["blockers"] == []
    back = admin.post(f"{base}/rollback", {})
    assert back.status_code == 200 and _item(back.json())["state"] == "rolled_back"
    assert agents.agents["a1"]["model"] == "medium"


def test_a_refusal_of_the_evidence_is_a_notice_and_decides_nothing(monkeypatch):
    fixture, agents, evidence, uid = _world(monkeypatch)
    evidence.failing = ["hard_gates_all_pass"]
    answer = fixture.person("ap-admin").post(f"{ITEM.format(uid)}/decision", GOOD)
    assert answer.status_code == 422 and answer.json()["detail"]["code"] == "model_upgrade_evidence_refused"
    assert "hard_gates_all_pass" in answer.json()["detail"]["message"]
    page = fixture.person("ap-admin").get(f"{PATH}/{uid}").json()
    assert _item(page)["state"] == "to_review" and _item(page)["decision"] is None


def test_a_switch_before_approval_says_why_and_changes_no_agent(monkeypatch):
    fixture, agents, evidence, uid = _world(monkeypatch)
    answer = fixture.person("ap-admin").post(f"{ITEM.format(uid)}/switch", {})
    assert answer.status_code == 409 and answer.json()["detail"]["code"] == "model_upgrade_not_ready"
    assert agents.agents["a1"]["model"] == "medium" and agents.runs == 0


def test_people_who_may_not_decide_are_refused_and_nothing_is_written(monkeypatch):
    fixture, agents, evidence, uid = _world(monkeypatch)
    base = ITEM.format(uid)
    for who in ("ap-viewer", "auditor"):
        assert fixture.person(who).post(f"{base}/decision", GOOD).status_code == 403, who
    assert evidence.calls == []
    page = fixture.person("ap-admin").get(f"{PATH}/{uid}").json()
    assert _item(page)["decision"] is None


def test_a_reviewer_decides_but_cannot_switch_agents(monkeypatch):
    fixture, agents, evidence, uid = _world(monkeypatch)
    base = ITEM.format(uid)
    reviewer = fixture.person("ap-reviewer")
    seen = _item(reviewer.get(f"{PATH}/{uid}").json())["can"]
    assert seen["decide"] is True and seen["switch"] is False and seen["rollback"] is False
    assert reviewer.post(f"{base}/decision", GOOD).status_code == 200
    refused = reviewer.post(f"{base}/switch", {})
    assert refused.status_code == 403
    assert agents.agents["a1"]["model"] == "medium" and agents.runs == 0  # not even the agents the person may touch


def test_unknown_fields_a_short_reason_and_a_wrong_decision_are_refused_before_anything_is_read(monkeypatch):
    fixture, agents, evidence, uid = _world(monkeypatch)
    admin, base = fixture.person("ap-admin"), ITEM.format(uid)
    assert admin.post(f"{base}/decision", {**GOOD, "org_id": "x"}).status_code == 422
    assert admin.post(f"{base}/decision", {**GOOD, "decision": "maybe"}).status_code == 422
    assert admin.post(f"{base}/decision", {**GOOD, "rationale": ""}).status_code == 422
    short = admin.post(f"{base}/decision", {**GOOD, "rationale": "ok"})
    assert short.status_code == 422 and "rationale" in str(short.json())
    assert evidence.calls == []


def test_a_prompt_that_is_not_in_the_upgrade_or_not_shared_is_a_plain_404(monkeypatch):
    fixture, agents, evidence, uid = _world(monkeypatch, sees=(CLAIMS,))
    admin = fixture.person("ap-admin")
    for suffix, call in (("decision", lambda u: admin.post(u, GOOD)), ("switch", lambda u: admin.post(u, {}))):
        assert call(f"{PATH}/{uid}/items/{UNDERWRITING}/{suffix}").status_code == 404  # not shared with the person
        assert call(f"{PATH}/{uid}/items/nope/{suffix}").status_code == 404
        assert call(f"{PATH}/nope/items/{UNDERWRITING}/{suffix}").status_code == 404
    assert admin.get(f"{PATH}/{uid}/items/{UNDERWRITING}/switch/impact").status_code == 404
    assert evidence.calls == [] and agents.runs == 0


def test_the_decision_of_the_person_who_started_the_upgrade_is_recorded_as_self_approved(monkeypatch):
    fixture, agents, evidence, uid = _world(monkeypatch)
    answer = fixture.person("ap-admin").post(f"{ITEM.format(uid)}/decision", GOOD)  # the same person started it
    assert _item(answer.json())["decided"]["self_approved"] is True


@pytest.mark.parametrize("step", ["decision", "switch", "rollback"])
def test_the_new_routes_are_declared(step):
    from lighthouse_poc.api.permissions import ROUTES

    assert ("POST", f"/api/platform/model-upgrades/{{upgrade_id}}/items/{{prompt}}/{step}") in ROUTES


def test_the_agents_adapter_finds_the_agents_of_the_prompt_that_run_on_the_model_or_follow_it():
    from dataclasses import replace

    from lighthouse_poc.api.model_upgrade_agents import AgentsAdapter
    from lighthouse_poc.platform.agent_registry import DEFAULT_AGENT, AgentVersion

    def agent(agent_id, model, prompt="ws.s.uw", org=AP, status="live"):
        return replace(
            DEFAULT_AGENT,
            agent_id=agent_id,
            org_id=org,
            status=status,
            version=AgentVersion(1, prompt, "champion", model),
        )

    entries = [
        agent("own", "medium"),
        agent("follows", None),
        agent("other-model", "small"),
        agent("short-name", "medium", prompt="uw"),  # the registry may keep the short name
        agent("other-prompt", "medium", prompt="ws.s.claims"),
        agent("other-org", "medium", org="gb"),
        agent("retired", "medium", status="retired"),
    ]
    services = type("S", (), {"fresh_agents": lambda self: (entries, {"source": "registry"})})()
    adapter = AgentsAdapter(services, lambda: "medium", writer=None)
    assert [a.agent_id for a in adapter.running_on(AP, "ws.s.uw", "medium")] == ["own", "follows", "short-name"]
    elsewhere = AgentsAdapter(services, lambda: "small", writer=None)  # the app's default is another model
    assert [a.agent_id for a in elsewhere.running_on(AP, "ws.s.uw", "medium")] == ["own", "short-name"]
    broken = type("S", (), {"fresh_agents": lambda self: ([], {"source": "none"})})()
    with pytest.raises(RuntimeError):
        AgentsAdapter(broken, lambda: None, writer=None).running_on(AP, "ws.s.uw", "medium")


def test_where_self_approval_is_blocked_the_person_who_started_the_upgrade_cannot_approve_it_but_may_reject(
    monkeypatch,
):
    fixture, agents, evidence, uid = _world(monkeypatch)
    store = fixture.application.state.services.access_runtime.store
    store.set_org_self_approval(AP, "blocked")
    admin, base = fixture.person("ap-admin"), ITEM.format(uid)
    refused = admin.post(f"{base}/decision", GOOD)  # the same person started it
    assert refused.status_code == 403 and evidence.calls == []
    assert _item(fixture.person("ap-reviewer").get(f"{PATH}/{uid}").json())["decision"] is None
    assert (
        admin.post(f"{base}/decision", {**GOOD, "decision": "rejected"}).status_code == 200
    )  # a rejection is no approval


def test_where_self_approval_is_blocked_a_colleague_may_approve(monkeypatch):
    fixture, agents, evidence, uid = _world(monkeypatch)
    fixture.application.state.services.access_runtime.store.set_org_self_approval(AP, "blocked")
    answer = fixture.person("ap-reviewer").post(f"{ITEM.format(uid)}/decision", GOOD)  # not the starter
    assert answer.status_code == 200 and _item(answer.json())["decided"]["self_approved"] is False


def test_the_evidence_adapter_hands_the_decision_to_the_release_checks_as_they_name_it():
    """Found by running it: the checks of a release know "approved" and "rejected" (approval.APPROVE, REJECT) and refuse
    any other word, which a double that accepted anything had hidden."""
    from lighthouse_poc.api.model_upgrade_agents import EvidenceAdapter
    from lighthouse_poc.approval import APPROVE, REJECT

    seen = []

    class Registry:
        def review(self, name, version, run_id, decision):
            assert decision in (APPROVE, REJECT)
            seen.append((name, version, run_id, decision))
            return {"checks": [{"name": "eval_run", "passed": True, "detail": "ok"}, {"name": "x", "passed": False}]}

    adapter = EvidenceAdapter(type("S", (), {"registry_service": Registry()})())
    assert adapter.check("p", "3", "run-1", "approved") == [("eval_run", True, "ok"), ("x", False, "")]
    adapter.check("p", "3", "run-1", "rejected")
    assert [s[3] for s in seen] == ["approved", "rejected"]


def test_the_per_organization_helper_makes_each_object_once_even_when_two_requests_come_together():
    import threading

    from lighthouse_poc.api.model_upgrades import _Lock

    made, helper, got = [], _Lock(), []
    building, release = threading.Event(), threading.Event()

    def build(org_id):
        building.set()  # the first request is inside the build; the others must wait for it
        release.wait(10)
        made.append(org_id)
        return object()

    threads = [threading.Thread(target=lambda: got.append(helper.get("org-a", build))) for _ in range(4)]
    threads[0].start()
    assert building.wait(10)
    for t in threads[1:]:
        t.start()
    release.set()
    for t in threads:
        t.join(10)
    assert made == ["org-a"] and len({id(g) for g in got}) == 1


def test_the_routes_make_the_changer_of_an_organization_once(monkeypatch):
    """Seen: a changer made again on every request has its own adapters; one per organization is what the lock relies on."""
    from lighthouse_poc.api import model_upgrades

    fixture, agents, evidence, uid = _world(monkeypatch)
    built = []
    monkeypatch.setattr(model_upgrades, "AgentsAdapter", lambda services, default, writer: built.append(1) or agents)
    admin, base = fixture.person("ap-admin"), ITEM.format(uid)
    assert admin.post(f"{base}/decision", GOOD).status_code == 200
    assert admin.get(f"{base}/switch/impact").status_code == 200
    assert admin.post(f"{base}/switch", {}).status_code == 200
    assert admin.get(f"{base}/rollback/impact").status_code == 200
    assert built == [1]


def test_a_switch_and_its_impact_read_the_published_version_afresh_not_as_the_page_kept_it(monkeypatch):
    """Seen: approved on version 3, another version published, the page read within 30 s: the switch answered 200 and
    the agent ran on the replacement with a prompt version nobody evaluated on it."""
    fixture, agents, evidence, uid = _world(monkeypatch)
    admin, base = fixture.person("ap-admin"), ITEM.format(uid)
    assert admin.post(f"{base}/decision", GOOD).status_code == 200
    assert admin.get(f"{PATH}/{uid}").status_code == 200  # the page has just read the published version
    fixture.published[UNDERWRITING] = "4"  # another version is published
    impact = admin.get(f"{base}/switch/impact").json()
    assert impact["blockers"] and "evaluate" in str(impact["blockers"]).lower()
    admin.get(f"{PATH}/{uid}")  # a read of the page keeps the new version for a moment, too
    fixture.published[UNDERWRITING] = "5"
    refused = admin.post(f"{base}/switch", {})
    assert refused.status_code == 409
    assert agents.agents["a1"]["model"] == "medium" and agents.runs == 0  # nothing was written


def test_a_decision_reads_the_published_version_afresh_too(monkeypatch):
    fixture, agents, evidence, uid = _world(monkeypatch)
    admin, base = fixture.person("ap-admin"), ITEM.format(uid)
    assert admin.get(f"{PATH}/{uid}").status_code == 200  # the page kept version 3
    fixture.published[UNDERWRITING] = "4"
    refused = admin.post(f"{base}/decision", GOOD)
    assert refused.status_code == 409
    assert evidence.calls == []
    assert _item(admin.get(f"{PATH}/{uid}").json())["decision"] is None


def test_a_switch_alone_reads_the_published_version_afresh(monkeypatch):
    """Without the impact in between: the page kept version 3, version 4 was published, the switch must refuse."""
    fixture, agents, evidence, uid = _world(monkeypatch)
    admin, base = fixture.person("ap-admin"), ITEM.format(uid)
    assert admin.post(f"{base}/decision", GOOD).status_code == 200
    admin.get(f"{PATH}/{uid}")  # the page keeps version 3
    fixture.published[UNDERWRITING] = "4"
    assert admin.post(f"{base}/switch", {}).status_code == 409
    assert agents.agents["a1"]["model"] == "medium" and agents.runs == 0
