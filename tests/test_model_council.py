"""MM11: the model council's decisions (docs/spec-model-management.md, MG-D6, MG-D7, MG-D12): allow, reject and withdraw
with a reason, nobody on their own proposal, many approvals confirmed at once, the register changed while deciding, the
auditor reads only, the impact before withdrawing, and the records. Providers and models are made up; the use cases are
underwriting and member questions as well as claims."""

from datetime import date, timedelta

import pytest

from lighthouse_poc.access.model import Scope
from lighthouse_poc.platform.model_register.council import (
    ALLOW,
    CONFIRMED,
    NOT_FOUND,
    NOT_WAITING,
    OWN,
    REJECT,
    WITHDRAW,
    DecisionInvalid,
    DecisionRefused,
    confirmations,
    decision_from_form,
    decisions_csv,
    queue_filter,
)
from test_model_register import PATH, _entry
from test_model_register_csv import _fixture

TODAY = date(2026, 12, 25)
ME = "grace@example.com"


def _decide(form, current=None, savers=(), override=False):
    current = current or _entry(status="proposed", uses=("app", "judge"))
    return decision_from_form({"version": "", **form}, current, ME, lambda: savers, override, today=TODAY)


# ------------------------------------------------------------------ the rules
def test_allowing_sets_the_status_uses_conditions_and_review_date():
    made = _decide(
        {
            "decision": ALLOW,
            "uses": ["app"],
            "conditions": "No personal data",
            "rationale": "Met the scorecard",
            "review_on": "2027-06-30",
        }  # fmt: skip
    )
    assert made.status == "allowed" and made.entry.uses == ("app",) and made.entry.conditions == "No personal data"
    assert made.entry.review_on == date(2027, 6, 30) and made.rationale == "Met the scorecard" and not made.overridden


@pytest.mark.parametrize(
    "form, field",
    [
        ({"decision": ALLOW}, "rationale"),  # a decision without a reason is refused
        ({"decision": ALLOW, "rationale": "   "}, "rationale"),
        ({"decision": "approve", "rationale": "x"}, "decision"),
        ({"decision": ALLOW, "rationale": "x", "uses": ["embedding"]}, "uses"),  # not for a chat model
        ({"decision": ALLOW, "rationale": "x", "uses": []}, "uses"),
        ({"decision": ALLOW, "rationale": "x", "review_on": "2026-12-25"}, "review_on"),  # not after today
        ({"decision": ALLOW, "rationale": "x", "review_on": "next year"}, "review_on"),
        ({"decision": ALLOW, "rationale": "x" * 1001}, "rationale"),
        ({"decision": ALLOW, "rationale": "x", "status": "allowed"}, "status"),
    ],
)
def test_the_dialog_says_which_field_needs_attention(form, field):
    with pytest.raises(DecisionInvalid) as wrong:
        _decide(form)
    assert field in wrong.value.fields


def test_nobody_decides_on_their_own_proposal_and_the_superadmin_override_is_said():
    with pytest.raises(DecisionRefused) as own:
        _decide({"decision": REJECT, "rationale": "Not needed"}, savers={"GRACE@example.com ", "ada@example.com"})
    assert own.value.reason == "own_proposal" and "another member of the council" in str(own.value)
    made = _decide({"decision": REJECT, "rationale": "Not needed"}, savers={ME}, override=True)
    assert made.status == "rejected" and made.overridden
    assert not _decide({"decision": REJECT, "rationale": "Not needed"}, savers={"ada@example.com"}).overridden


def test_the_register_changed_while_the_dialog_was_open():
    current = _entry(status="proposed", valid_from="2026-12-25 10:00:00")
    with pytest.raises(DecisionRefused) as changed:
        decision_from_form(
            {"decision": ALLOW, "rationale": "x", "version": "2026-12-25 09:00:00"},
            current,
            ME,
            lambda: (),
            today=TODAY,
        )
    assert changed.value.reason == "changed" and "changed while you were deciding" in str(changed.value)


@pytest.mark.parametrize(
    "status, decision, ok",
    [
        ("proposed", ALLOW, True),
        ("to_confirm", ALLOW, True),
        ("allowed", ALLOW, True),  # renewed at its review
        ("proposed", REJECT, True),
        ("allowed", REJECT, False),
        ("rejected", ALLOW, False),  # proposed again by an edit first
        ("allowed", WITHDRAW, True),
        ("proposed", WITHDRAW, False),
        ("withdrawn", WITHDRAW, False),
    ],
)
def test_each_decision_follows_only_the_statuses_it_can(status, decision, ok):
    form = {"decision": decision, "rationale": "x"}
    if ok:
        assert _decide(form, _entry(status=status)).status in ("allowed", "rejected", "withdrawn")
    else:
        with pytest.raises(DecisionRefused) as wrong:
            _decide(form, _entry(status=status))
        assert wrong.value.reason == "not_allowed_now"


def test_rejecting_or_withdrawing_keeps_what_was_agreed_on_record():
    allowed = _entry(
        status="allowed", uses=("app", "judge"), conditions="Only in underwriting", review_on=date(2027, 1, 1)
    )
    made = _decide({"decision": WITHDRAW, "rationale": "Provider retires it", "uses": ["app"]}, allowed)
    assert made.entry.uses == ("app", "judge") and made.entry.conditions == "Only in underwriting"


def test_confirming_many_says_what_happened_to_each():
    entries = {
        "rg-a": _entry(register_id="rg-a", status="to_confirm"),
        "rg-b": _entry(register_id="rg-b", status="allowed"),  # confirmed by a colleague meanwhile
        "rg-c": _entry(register_id="rg-c", status="to_confirm", model="Orion"),
    }
    savers = {"rg-a": {"ada@example.com"}, "rg-c": {ME}}
    found = confirmations(["rg-a", "rg-b", "rg-c", "rg-x", "rg-a"], entries, ME, lambda e: savers[e.register_id])
    assert [(c.register_id, c.outcome) for c in found] == [
        ("rg-a", CONFIRMED),
        ("rg-b", NOT_WAITING),
        ("rg-c", OWN),
        ("rg-x", NOT_FOUND),
    ]
    assert found[0].entry.status == "allowed" and found[0].entry.uses == entries["rg-a"].uses
    assert confirmations(["rg-c"], entries, ME, lambda e: savers[e.register_id], override=True)[0].outcome == CONFIRMED


def test_the_council_views_of_the_register():
    soon, later = TODAY + timedelta(30), TODAY + timedelta(200)
    assert queue_filter(_entry(status="to_confirm"), "waiting", TODAY)
    assert queue_filter(_entry(status="allowed", review_on=TODAY - timedelta(1)), "review_overdue", TODAY)
    assert not queue_filter(_entry(status="rejected", review_on=TODAY - timedelta(1)), "review_overdue", TODAY)
    assert queue_filter(_entry(status="allowed", retires_on=soon), "ending_soon", TODAY)
    assert not queue_filter(_entry(status="allowed", retires_on=later), "ending_soon", TODAY)
    assert not queue_filter(_entry(status="allowed"), "nonsense", TODAY)


def test_the_records_hold_who_what_why_and_when_and_formulas_are_made_safe():
    entries = {"rg-1": _entry()}
    text = decisions_csv(
        [{"register_id": "rg-1", "decision": "allowed", "uses": ["app"], "rationale": "=HYPERLINK(1)",
          "decided_by": ME, "decided_at": "2026-12-25 10:00:00+00:00", "source": "app", "decision_id": "dc-1"}],
        entries,
    )  # fmt: skip
    head, row = text.splitlines()[:2]
    assert head.startswith("decided_at,provider,model,versions,decision,uses,conditions,review_on,rationale")
    assert "Alibaba,Qwen,3.5,allowed,app" in row and ME in row and "'=HYPERLINK(1)" in row


# ------------------------------------------------------------------ the routes
def _council(fixture, persona="ap-admin"):
    """A council member who is not the superadmin: the persona gets model_council in Platform Team."""
    person = fixture.person(persona)
    me = person.get("/api/me").json()["principal"]
    runtime = fixture.application.state.services.access_runtime
    runtime.store.add_binding(me["principal_id"], "model_council", Scope.org("agenticplatform"), "test")
    person = fixture.person(persona)  # signed in again with the new role
    return person, me.get("email") or me.get("display_name")


def _form(entry_id, fixture, **kw):
    current = fixture.profile.register.get()[entry_id]
    return {"decision": ALLOW, "rationale": "Met the scorecard for underwriting and member questions",
            "version": current.valid_from or "", **kw}  # fmt: skip


def _proposed(fixture, who="platform-admin", model="Atlas"):
    body = {"provider": "Example Labs", "model": model, "versions": "4.6", "platforms": ["local"], "type": "chat",
            "uses": ["app"]}  # fmt: skip
    assert fixture.person(who).post(PATH, body).status_code == 201
    return next(k for k, v in fixture.table.rows.items() if v["model"] == model)


def test_a_council_member_takes_a_proposed_model_to_a_decision(monkeypatch):
    fixture = _fixture(monkeypatch)
    rid = _proposed(fixture)
    council, _ = _council(fixture, "ap-admin")
    assert council.get(PATH).json()["can_decide"] and council.get(f"{PATH}/{rid}").json()["can_decide"]
    fixture.sql.clear()
    done = council.post(
        f"{PATH}/{rid}/decision", _form(rid, fixture, review_on="2027-12-31", conditions="Synthetic only")
    )
    assert done.status_code == 200, done.text
    assert done.json() == {"register_id": rid, "status": "allowed", "overridden": False}
    written = [s for batch in fixture.sql for s in batch]
    assert "model_decision" in written[0] and "'app'" in written[0]  # the record first, then the entry, then its switch
    assert written[1].startswith("INSERT INTO") and written[2].startswith("UPDATE")
    assert fixture.table.rows[rid]["status"] == "allowed" and fixture.table.rows[rid]["conditions"] == "Synthetic only"
    again = council.post(f"{PATH}/{rid}/decision", _form(rid, fixture, decision=REJECT))
    assert again.status_code == 409 and "cannot be rejected" in again.json()["detail"]


def test_a_council_member_cannot_decide_on_their_own_proposal(monkeypatch):
    fixture = _fixture(monkeypatch)
    council, name = _council(fixture, "ap-admin")
    rid = _proposed(fixture, who="ap-admin")
    monkeypatch.setattr(
        fixture.profile.register, "histories", lambda ids: {rid: [{**fixture.table.rows[rid], "proposed_by": name}]}
    )
    fixture.sql.clear()
    refused = council.post(f"{PATH}/{rid}/decision", _form(rid, fixture))
    assert refused.status_code == 409 and "another member of the council" in refused.json()["detail"]
    assert fixture.sql == [] and fixture.table.rows[rid]["status"] == "proposed"


def test_the_superadmins_override_is_audited(monkeypatch):
    fixture = _fixture(monkeypatch)
    admin = fixture.person("platform-admin")
    name = admin.get("/api/me").json()["principal"]
    name = name.get("email") or name.get("display_name")
    rid = _proposed(fixture)
    monkeypatch.setattr(
        fixture.profile.register, "histories", lambda ids: {rid: [{**fixture.table.rows[rid], "proposed_by": name}]}
    )
    done = admin.post(f"{PATH}/{rid}/decision", _form(rid, fixture, decision=REJECT))
    assert done.status_code == 200 and done.json()["overridden"] is True
    events = fixture.application.state.services.access_runtime.store.events
    assert any("superadmin override" in str(e) and e["action"] == "model.register.decide" for e in events)


def test_the_register_changed_while_the_dialog_was_open_through_the_route(monkeypatch):
    fixture = _fixture(monkeypatch)
    rid = _proposed(fixture)
    council, _ = _council(fixture)
    stale = council.post(f"{PATH}/{rid}/decision", _form(rid, fixture, version="2026-01-01 00:00:00"))
    assert stale.status_code == 409 and "changed while you were deciding" in stale.json()["detail"]


def test_a_decision_without_a_reason_is_refused_and_nothing_is_written(monkeypatch):
    fixture = _fixture(monkeypatch)
    rid = _proposed(fixture)
    council, _ = _council(fixture)
    fixture.sql.clear()
    refused = council.post(f"{PATH}/{rid}/decision", _form(rid, fixture, rationale=""))
    assert refused.status_code == 422 and "rationale" in refused.json()["detail"]["fields"]
    assert fixture.sql == []


def test_confirming_many_with_one_no_longer_waiting(monkeypatch):
    fixture = _fixture(monkeypatch)
    ids = [_proposed(fixture, model=m) for m in ("Atlas", "Orion", "Vector")]
    for rid in ids[:2]:
        fixture.table.rows[rid]["status"] = "to_confirm"  # imported approvals (MM9)
    fixture.profile.register.refresh()
    council, _ = _council(fixture)
    fixture.sql.clear()
    done = council.post(f"{PATH}/confirm", {"ids": ids, "rationale": "Approved by the council on 2026-12-01"})
    assert done.status_code == 200, done.text
    body = done.json()
    assert body["confirmed"] == 2 and [r["outcome"] for r in body["results"]] == [CONFIRMED, CONFIRMED, NOT_WAITING]
    written = [s for batch in fixture.sql for s in batch]
    assert len(written) == 3 and "model_decision" in written[0]  # one record statement for both, one batch
    assert {fixture.table.rows[i]["status"] for i in ids[:2]} == {"allowed"}
    again = council.post(f"{PATH}/confirm", {"ids": ids[:2], "rationale": "again"}).json()
    assert again["confirmed"] == 0 and {r["outcome"] for r in again["results"]} == {NOT_WAITING}
    assert council.post(f"{PATH}/confirm", {"ids": ids, "rationale": ""}).status_code == 422


@pytest.mark.parametrize("persona", ["auditor", "ap-admin", "ap-viewer", "gb-admin"])
def test_people_outside_the_council_see_and_cannot_decide(monkeypatch, persona):
    fixture = _fixture(monkeypatch)
    rid = _proposed(fixture)
    person = fixture.person(persona)
    assert person.post(f"{PATH}/{rid}/decision", _form(rid, fixture)).status_code == 403
    assert person.post(f"{PATH}/confirm", {"ids": [rid], "rationale": "x"}).status_code == 403
    assert person.get(f"{PATH}/{rid}/impact").status_code == 403
    if persona in ("auditor", "ap-admin", "ap-viewer"):  # Platform Team and the auditor read the register and records
        listed = person.get(f"{PATH}?status=waiting").json()
        assert listed["total"] == 1 and listed["can_decide"] is False
        assert person.get(f"{PATH}/{rid}").json()["can_decide"] is False
        assert person.get(f"{PATH}/decisions/export").status_code == 200
    assert fixture.table.rows[rid]["status"] == "proposed"


def test_the_council_views_are_filters_of_the_list_with_their_counts(monkeypatch):
    soon = (date.today() + timedelta(20)).isoformat()
    fixture = _fixture(monkeypatch)
    rid = _proposed(fixture)
    fixture.table.rows[rid].update(status="allowed", retires_on=soon, review_on="2020-01-01")
    fixture.profile.register.refresh()
    viewer = fixture.person("ap-viewer")
    listed = viewer.get(PATH).json()
    assert listed["counts"]["ending_soon"] == 1 and listed["counts"]["review_overdue"] == 1
    assert viewer.get(f"{PATH}?status=ending_soon").json()["total"] == 1
    assert viewer.get(f"{PATH}?status=review_overdue").json()["total"] == 1
    assert viewer.get(f"{PATH}?status=waiting").json()["total"] == 0


def test_impact_names_the_catalog_models_of_the_entry_before_withdrawing(monkeypatch):
    fixture = _fixture(monkeypatch)
    rid = _proposed(fixture)
    council, _ = _council(fixture)
    nothing = council.get(f"{PATH}/{rid}/impact").json()
    assert nothing["blockers"] == [] and nothing["models"] == [] and "nothing that runs now" in nothing["effects"][0]
    assert council.get(f"{PATH}/rg-none/impact").status_code == 404


def test_the_decisions_export_is_a_csv_for_the_records(monkeypatch):
    fixture = _fixture(monkeypatch)
    viewer = fixture.person("ap-viewer")
    got = viewer.get(f"{PATH}/decisions/export")
    assert got.status_code == 200 and got.headers["content-type"].startswith("text/csv")
    assert got.text.startswith("decided_at,provider,model")


def test_a_register_that_cannot_be_written_is_a_notice_and_nothing_is_decided(monkeypatch):
    fixture = _fixture(monkeypatch)
    rid = _proposed(fixture)
    council, _ = _council(fixture)

    def down(statements):
        raise RuntimeError("database down")

    monkeypatch.setattr(fixture.services, "execute_all", down)
    refused = council.post(f"{PATH}/{rid}/decision", _form(rid, fixture))
    assert refused.status_code == 503 and refused.json()["detail"]["code"] == "model_register_unreadable"
    assert "database down" not in refused.text
