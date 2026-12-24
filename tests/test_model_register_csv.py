"""MM9: the model register by CSV file (docs/spec-model-management.md, MG-D7): template, check before import, faults
explained, approvals to confirm, result and export. Providers and models are made up."""

import csv
import io
from datetime import date, datetime, timezone

import pytest

from lighthouse_poc.platform.dialect import DatabricksDialect, PostgresDialect
from lighthouse_poc.platform.model_register import (
    NOT_ALLOWED,
    ModelPolicy,
    RegisterEntry,
    RegisterInvalid,
    entry_from_form,
)
from lighthouse_poc.platform.model_register.csv_import import (
    ADD,
    COLUMNS,
    CONFIRM,
    FAULT,
    MAX_ROWS,
    UNCHANGED,
    UPDATE,
    RegisterFileInvalid,
    RegisterImport,
    export_csv,
    read_register_file,
    savers_since_decision,
    template_csv,
)
from test_model_register import PATH, Fixture, _entry, _register, _small_allowed, _world

ME = "ada@example.com"


def _row(**cells) -> dict:
    base = dict(
        provider="Example Labs", model="Atlas", versions="4.6", platforms="local", type="chat", released_on="",
        retires_on="", status="proposed", reference="", review_on="", uses="app", conditions="", note="",
    )  # fmt: skip
    return {**base, **cells}


def _file(*rows: dict, prefix: bytes = b"") -> bytes:
    """A file as a person's spreadsheet writes it: cells as they are (``write_csv`` would make a formula cell safe)."""
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(COLUMNS)
    writer.writerows([[r[c] for c in COLUMNS] for r in rows])
    return prefix + out.getvalue().encode()


def _check(*rows: dict, entries=(), council=False, actor=ME):
    ids = iter(f"rg-n{i}" for i in range(1000))
    return RegisterImport(entries, actor, council, new_id=lambda: next(ids)).check(read_register_file(_file(*rows)))


# ------------------------------------------------------------------ reading the file
def test_the_template_shows_every_version_form_and_imports_cleanly():
    rows = read_register_file(template_csv().encode())
    versions = [fields["versions"] for _, fields, _ in rows]
    assert versions == ["4.6", "4.7-4.9", "6.x", ""]  # exact, range, major and an embeddings model without a version
    assert [fields["type"] for _, fields, _ in rows][-1] == "embeddings"
    admin = _check(*[dict(zip(COLUMNS, r)) for r in _template_rows()])
    assert [r.outcome for r in admin] == [ADD, ADD, CONFIRM, ADD]  # the allowed row waits for the council
    council = _check(*[dict(zip(COLUMNS, r)) for r in _template_rows()], council=True)
    assert [r.outcome for r in council] == [ADD] * 4 and council[2].status == "allowed" and council[2].decision


def _template_rows():
    return list(csv.reader(io.StringIO(template_csv())))[1:]


@pytest.mark.parametrize(
    "cell, expected",
    [
        ("", None),
        ("Not announced", None),
        ("not listed", None),
        (" NOT LISTED ", None),
        ("2027-03-31", date(2027, 3, 31)),
    ],
)
def test_dates_are_iso_and_empty_not_announced_and_not_listed_mean_unknown(cell, expected):
    result = _check(_row(retires_on=cell, released_on="2026-01-05"))[0]
    assert result.outcome == ADD and result.entry.retires_on == expected


@pytest.mark.parametrize("cell", ["31/03/2027", "2027-02-30", "soon"])
def test_a_date_in_another_form_is_a_fault_in_words(cell):
    result = _check(_row(review_on=cell))[0]
    assert result.outcome == FAULT and result.fault.startswith("review on must be")


@pytest.mark.parametrize("versions", ["4.6", "4.5-4.8", "6.x", "4.5.x", ""])
def test_every_version_form_is_read(versions):
    result = _check(_row(versions=versions))[0]
    assert result.outcome == ADD and result.entry.versions == versions


def test_a_version_that_is_none_of_the_forms_is_a_fault_in_words():
    result = _check(_row(versions="latest"))[0]
    assert result.outcome == FAULT and "versions" in result.fault and "4.6, 4.5-4.8, 6.x" in result.fault


def test_platforms_and_uses_are_separated_by_semicolons_and_types_and_uses_follow_the_form():
    ok = _check(_row(platforms="local; bedrock ;", uses="APP;judge"))[0]
    assert ok.entry.platforms == ("local", "bedrock") and ok.entry.uses == ("app", "judge")
    wrong = _check(_row(type="embeddings", uses="app", model="Vector"))[0]
    assert wrong.outcome == FAULT and "uses cannot include app for a embeddings model" in wrong.fault


def test_excels_byte_order_mark_is_accepted_and_a_formula_cell_refuses_the_whole_file():
    assert read_register_file(_file(_row(), prefix=b"\xef\xbb\xbf"))[0][1]["provider"] == "Example Labs"
    with pytest.raises(RegisterFileInvalid) as refused:
        read_register_file(_file(_row(), _row(model="Nova", note="=HYPERLINK(1)")))
    assert refused.value.reason == "formula" and refused.value.notice_message.startswith("Row 3 has a cell")
    with pytest.raises(RegisterFileInvalid) as too_many:
        read_register_file(_file(*[_row(model=f"M{i}") for i in range(MAX_ROWS + 1)]))
    assert too_many.value.reason == "too_many_rows" and "models" in str(too_many.value)


# ------------------------------------------------------------------ rows against each other and the register
def test_two_rows_for_the_same_model_and_versions_the_second_is_a_fault():
    results = _check(_row(), _row(provider=" example  labs ", model="ATLAS", note="again"))
    assert [r.outcome for r in results] == [ADD, FAULT] and results[
        1
    ].fault == "the same model and versions are on row 2"


def test_versions_that_overlap_inside_the_file_or_with_the_register_are_faults():
    inside = _check(_row(versions="4.5-4.8"), _row(versions="4.7"))
    assert (
        inside[1].outcome == FAULT
        and "overlap the versions of another entry of this model (4.5-4.8)" in inside[1].fault
    )
    register = [_entry(register_id="rg-a", provider="Example Labs", model="Atlas", versions="6.x")]
    clash = _check(_row(versions="6.2"), entries=register)[0]
    assert clash.outcome == FAULT and "(6.x)" in clash.fault
    other_model = _check(_row(model="Nova", versions="6.2"), entries=register)[0]
    assert other_model.outcome == ADD


def test_a_row_matching_an_entry_updates_it_or_leaves_it_unchanged():
    current = _entry(register_id="rg-a", provider="Example Labs", model="Atlas", versions="4.6", status="proposed")
    same = _check(_row(), entries=[current])[0]
    assert same.outcome == UNCHANGED and same.entry is None and same.status == "proposed"
    noted = _check(_row(note="a note"), entries=[current])[0]
    assert noted.outcome == UPDATE and noted.register_id == "rg-a" and noted.entry.note == "a note"


def test_editing_what_the_council_agreed_to_sends_an_allowed_entry_back_to_proposed():
    allowed = _entry(register_id="rg-a", provider="Example Labs", model="Atlas", versions="4.6", reference="ARB-1")
    widened = _check(_row(platforms="local;bedrock", reference="ARB-1"), entries=[allowed])[0]
    assert widened.outcome == UPDATE and widened.status == "proposed"
    note_only = _check(_row(note="checked", reference="ARB-1"), entries=[allowed])[0]
    assert note_only.outcome == UPDATE and note_only.status == "allowed"


# ------------------------------------------------------------------ what the council decided stays decided (review of #268)
AGREED = dict(register_id="rg-a", provider="Example Labs", model="Atlas", versions="4.6", status="allowed",
              reference="ARB-1", conditions="No personal data", review_on=date(2027, 3, 31))  # fmt: skip
EXPORTED = dict(status="allowed", reference="ARB-1", conditions="No personal data", review_on="2027-03-31")


@pytest.mark.parametrize(
    "change",
    [{"conditions": ""}, {"review_on": "2037-03-31"}, {"uses": "app;judge"}, {"platforms": "local;bedrock"}],
    ids=["condition removed", "review date ten years on", "judge added", "platform added"],
)
@pytest.mark.parametrize("council", [False, True], ids=["administrator", "council member"])
def test_an_edited_export_sends_an_allowed_entry_back_to_proposed_and_records_no_approval(change, council):
    result = _check(_row(**{**EXPORTED, **change}), entries=[_entry(**AGREED)], council=council)[0]
    assert result.outcome == UPDATE and result.status == "proposed" and not result.decision, result


def test_an_export_with_only_a_new_note_keeps_the_entry_allowed_without_a_new_approval():
    result = _check(_row(**EXPORTED, note="checked again"), entries=[_entry(**AGREED)], council=True)[0]
    assert result.outcome == UPDATE and result.status == "allowed" and not result.decision


@pytest.mark.parametrize("decided", ["rejected", "withdrawn"])
@pytest.mark.parametrize("council", [False, True], ids=["administrator", "council member"])
def test_an_older_export_never_brings_back_what_the_council_rejected_or_withdrew(decided, council):
    since = _entry(**{**AGREED, "status": decided})
    for row in (_row(**EXPORTED), _row(**{**EXPORTED, "status": "proposed"}), _row(**{**EXPORTED, "note": "x"})):
        result = _check(row, entries=[since], council=council)[0]
        assert result.outcome == FAULT and not result.decision and result.entry is None
        assert result.fault.startswith("the model council " + ("rejected" if decided == "rejected" else "withdrew"))
        assert "edit it in the app to propose it again" in result.fault
    as_exported = _check(_row(**{**EXPORTED, "status": decided}), entries=[since], council=council)[0]
    assert as_exported.outcome == UNCHANGED  # the current export of a rejected or withdrawn entry reads back unchanged


def test_everybody_who_saved_an_entry_since_the_last_decision_counts_as_its_proposer():
    history = [  # newest first, as ModelRegister.history gives it
        {"status": "proposed", "proposed_by": "grace@example.com"},  # a colleague corrected the note
        {"status": "proposed", "proposed_by": "ADA@example.com"},  # the council member's own proposal
        {"status": "allowed", "proposed_by": "linus@example.com"},  # the last decision: older saves do not count
        {"status": "proposed", "proposed_by": "ken@example.com"},
    ]
    assert savers_since_decision(history) == {"grace@example.com", "ADA@example.com"}
    entry = _entry(register_id="rg-a", provider="Example Labs", model="Atlas", versions="4.6", status="proposed",
                   proposed_by="grace@example.com")  # fmt: skip
    row = _row(status="allowed", reference="ARB-7")
    last_only = RegisterImport([entry], ME, True).check(read_register_file(_file(row)))[0]
    assert last_only.status == "allowed"  # the gap the review found, without the history
    mine = RegisterImport([entry], ME, True, savers=lambda e: savers_since_decision(history))
    assert mine.check(read_register_file(_file(row)))[0].status == "to_confirm"


# ------------------------------------------------------------------ approvals (MG-D7)
def test_an_allowed_row_needs_the_approvals_reference():
    result = _check(_row(status="allowed"), council=True)[0]
    assert result.outcome == FAULT and result.fault == "an allowed row needs the approval's reference"


def test_an_administrators_allowed_rows_wait_for_the_council_and_a_council_members_do_not():
    admin = _check(_row(status="allowed", reference="ARB-7"))[0]
    assert admin.outcome == CONFIRM and admin.status == "to_confirm" and not admin.decision
    council = _check(_row(status="allowed", reference="ARB-7"), council=True)[0]
    assert council.outcome == ADD and council.status == "allowed" and council.decision
    waiting = _entry(register_id="rg-a", provider="Example Labs", model="Atlas", versions="4.6", status="proposed")
    confirmed = _check(_row(status="allowed", reference="ARB-7"), entries=[waiting], council=True)[0]
    assert confirmed.outcome == UPDATE and confirmed.status == "allowed" and confirmed.decision


def test_a_council_member_does_not_approve_their_own_proposal_by_file():
    mine = RegisterEntry("rg-a", "Example Labs", "Atlas", "4.6", ("local",), "chat", status="proposed", uses=("app",),
                         proposed_by="Ada@Example.com")  # fmt: skip
    result = _check(_row(status="allowed", reference="ARB-7"), entries=[mine], council=True)[0]
    assert result.outcome == CONFIRM and result.status == "to_confirm" and not result.decision


@pytest.mark.parametrize("status", ["rejected", "withdrawn", "to_confirm", "maybe"])
def test_a_file_never_rejects_withdraws_or_sets_a_status_of_its_own(status):
    result = _check(_row(status=status, reference="ARB-7"), council=True)[0]
    assert result.outcome == FAULT and "cannot be set by a file" in result.fault


def test_models_missing_from_the_file_stay_as_they_are():
    register = [_entry(register_id="rg-a", provider="Meta", model="Llama", versions="3.x")]
    results = _check(_row(), entries=register)
    assert [r.register_id for r in results] == ["rg-n0"]  # nothing about rg-a: it is neither changed nor deleted


def test_an_approval_to_confirm_is_not_allowed_and_says_why():
    entry, (key, fields) = _small_allowed(status="to_confirm")
    profile, _, _ = _world(entries=[entry], catalog=[(key, fields)])
    found = ModelPolicy(profile).verdict("small", "app")
    assert found.state == NOT_ALLOWED
    assert "is an approval the council has not confirmed yet and waits for the council" in found.reason, found


def test_editing_what_an_approval_to_confirm_covers_proposes_it_again():
    waiting = _entry(status="to_confirm", reference="ARB-7")
    form = {"provider": "Alibaba", "model": "Qwen", "versions": "3.5", "platforms": ["local", "bedrock"], "type": "chat",
            "uses": ["app"], "reference": "ARB-7"}  # fmt: skip
    assert entry_from_form(form, waiting, [waiting]).status == "proposed"
    assert entry_from_form({**form, "platforms": ["local"], "note": "x"}, waiting, [waiting]).status == "to_confirm"


# ------------------------------------------------------------------ the SQL
@pytest.mark.parametrize("dialect", [DatabricksDialect(), PostgresDialect()])
def test_a_council_import_writes_the_entry_and_its_decision_once_in_both_dialects(dialect):
    register, _ = _register(dialect=dialect)
    plan = RegisterImport([], "o'neil@example.com", True, new_id=lambda: "rg-x")
    results = plan.check(read_register_file(_file(_row(status="allowed", reference="ARB-7", note="it's fine"))))
    sql = plan.statements(register, results, datetime(2026, 12, 24, 10, tzinfo=timezone.utc))
    decision = [s for s in sql if "model_decision" in s]
    assert len(decision) == 1 and "'csv'" in decision[0] and "'allowed'" in decision[0] and "'ARB-7'" in decision[0]
    assert dialect.literal("o'neil@example.com") in decision[0] and "DELETE" not in "\n".join(sql)
    waiting = RegisterImport([], ME, False).check(read_register_file(_file(_row(status="allowed", reference="ARB-7"))))
    assert not [s for s in plan.statements(register, waiting) if "model_decision" in s]


@pytest.mark.parametrize("dialect", [DatabricksDialect(), PostgresDialect()])
def test_any_number_of_rows_is_written_in_three_statements_decisions_first_and_switched_on_last(dialect):
    register, _ = _register(dialect=dialect)
    rows = [_row(model=f"M{i}", status="allowed" if i % 2 else "proposed", reference=f"ARB-{i}") for i in range(500)]
    plan = RegisterImport([], ME, True)
    sql = plan.statements(register, plan.check(read_register_file(_file(*rows))))
    assert len(sql) == 3
    assert sql[0].startswith("INSERT INTO c.m.model_decision") and sql[0].count("'csv'") == 250
    assert sql[1].startswith("INSERT INTO c.m.model_register") and sql[1].count("'Example Labs'") == 500
    assert "FALSE)" in sql[1].splitlines()[1]  # written not yet current
    assert sql[2].startswith("UPDATE c.m.model_register t SET is_current")  # one switch makes them all current
    plain = RegisterImport([], ME, False)
    assert len(plain.statements(register, plain.check(read_register_file(_file(*rows[:20]))))) == 2  # no approval


# ------------------------------------------------------------------ export, and importing it again
def test_the_export_imports_again_without_a_change():
    register = [
        _entry(register_id="rg-1", provider="Example Labs", model="Atlas", versions="4.5-4.8", status="allowed",
               reference="ARB-1", review_on=date(2027, 3, 31), conditions="No personal data", platforms=("local", "bedrock")),
        _entry(register_id="rg-2", provider="Example Labs", model="Atlas", versions="6.x", status="to_confirm", reference="ARB-2"),
        _entry(register_id="rg-3", provider="Sample AI", model="Orion", versions="", status="rejected", note="-not this one"),
        _entry(register_id="rg-4", provider="Sample AI", model="Vector", versions="2", type="embeddings",
               uses=("embedding",), status="withdrawn", retires_on=date(2027, 1, 31), released_on=date(2025, 1, 1)),
        _entry(register_id="rg-5", provider="Sample AI", model="Nova", versions="1.x", status="proposed", note="=see note"),
    ]  # fmt: skip
    text = export_csv(register)
    assert "'-not this one" in text and "'=see note" in text  # safe to open in a spreadsheet
    for council in (False, True):
        again = RegisterImport(register, ME, council).check(read_register_file(text.encode()))
        assert [r.outcome for r in again] == [UNCHANGED] * 5, [(r.outcome, r.fault) for r in again]


def test_twenty_models_with_ranges_and_unknown_dates_come_in_at_once_and_the_export_gives_them_back():
    rows = [
        _row(provider=f"Provider {i % 4}", model=f"Model {i}", versions=["4.6", "4.5-4.8", "6.x", ""][i % 4],
             retires_on=["", "Not announced", "Not listed", "2028-01-31"][i % 4], released_on="" if i % 3 else "2026-02-01",
             status="allowed" if i % 5 == 0 else "proposed", reference=f"ARB-{i}" if i % 5 == 0 else "")
        for i in range(20)
    ]  # fmt: skip
    results = _check(*rows, council=True)
    assert [r.outcome for r in results] == [ADD] * 20
    entries = [r.entry for r in results]
    again = RegisterImport(entries, ME, True).check(read_register_file(export_csv(entries).encode()))
    assert [r.outcome for r in again] == [UNCHANGED] * 20


# ------------------------------------------------------------------ the routes
def _fixture(monkeypatch, **kw):
    """MM8's app fixture, whose register table also sees what an import writes (all rows in one batch)."""
    fixture = Fixture(monkeypatch, **kw)
    batch = fixture.profile.register.batch_statements

    def statements(entries, actor, at=None):
        for entry in entries:
            fixture.table.put(entry, actor)
        return batch(entries, actor, at)

    monkeypatch.setattr(fixture.profile.register, "batch_statements", statements)
    return fixture


def _upload(person, data: bytes, check: bool):
    return person.client.post(
        f"{PATH}/import?check={1 if check else 0}",
        files={"file": ("register.csv", data, "text/csv")},
        headers={"x-lighthouse-csrf": person.client.cookies.get("lh_csrf")},
    )


def test_everyone_who_sees_the_register_gets_the_template_and_the_export(monkeypatch):
    fixture = _fixture(monkeypatch, entries=[_entry(register_id="rg-a", provider="Example Labs", model="Atlas")])
    viewer = fixture.person("ap-viewer")
    template = viewer.get(f"{PATH}/template")
    assert template.status_code == 200 and template.text == template_csv()
    assert "attachment" in template.headers["content-disposition"] and template.headers["content-type"].startswith(
        "text/csv"
    )
    export = viewer.get(f"{PATH}/export")
    assert export.status_code == 200 and export.text.splitlines()[1].startswith("Example Labs,Atlas,3.5,local,chat")


def test_only_platform_team_administrators_import(monkeypatch):
    fixture = _fixture(monkeypatch)
    for who in ("gb-admin", "ap-developer", "ap-viewer", "ap-reviewer"):
        assert _upload(fixture.person(who), _file(_row()), check=True).status_code == 403, who
        assert _upload(fixture.person(who), _file(_row()), check=False).status_code == 403, who
    assert fixture.sql == [] and fixture.table.rows == {}


def test_the_check_writes_nothing_and_the_import_writes_every_good_row_in_one_step(monkeypatch):
    fixture = _fixture(monkeypatch)
    admin = fixture.person("ap-admin")
    data = _file(_row(), _row(model="Nova", status="allowed", reference="ARB-3"), _row(model="Orion", versions="soon"))
    checked = _upload(admin, data, check=True).json()
    assert checked["checked"] and checked["summary"] == {
        "rows": 3, "add": 1, "update": 0, "unchanged": 0, "to_confirm": 1, "faults": 1,
    }  # fmt: skip
    assert fixture.sql == [] and fixture.table.rows == {}
    assert [r["outcome"] for r in checked["rows"]] == [ADD, CONFIRM, FAULT] and "versions" in checked["rows"][2][
        "fault"
    ]
    done = _upload(admin, data, check=False).json()
    assert len(fixture.sql) == 1  # one step
    assert not any("model_decision" in s for s in fixture.sql[0])  # an administrator records no approval
    assert [r["applied"] for r in done["rows"]] == ["added", "waits for confirmation", "not imported"]
    assert done["csv"].splitlines()[0] == "row,provider,model,versions,outcome,status,reason"
    statuses = sorted(r["status"] for r in fixture.table.rows.values())
    assert statuses == ["proposed", "to_confirm"]
    listed = fixture.person("ap-viewer").get(f"{PATH}?status=to_confirm").json()
    assert listed["total"] == 1 and listed["counts"]["to_confirm"] == 1
    assert fixture.person("ap-viewer").get(f"{PATH}?status=waiting").json()["total"] == 2  # what the council looks at
    again = _upload(admin, data, check=True).json()  # the same file after it was imported
    assert [r["outcome"] for r in again["rows"]] == [UNCHANGED, UNCHANGED, FAULT]


def test_a_council_members_approvals_are_recorded_as_decisions_from_a_file(monkeypatch):
    fixture = _fixture(monkeypatch)
    root = fixture.person("platform-admin")  # holds model.register.decide (ADR-045)
    done = _upload(root, _file(_row(status="allowed", reference="ARB-9")), check=False).json()
    assert done["council"] and done["rows"][0]["status"] == "allowed"
    decisions = [s for s in fixture.sql[0] if "model_decision" in s]
    assert len(decisions) == 1 and "'csv'" in decisions[0]


def test_a_refused_file_is_a_catalogued_notice_that_says_which_row(monkeypatch):
    fixture = _fixture(monkeypatch)
    admin = fixture.person("ap-admin")
    refused = _upload(admin, _file(_row(note="@SUM(1)")), check=True)
    body = refused.json()["detail"]
    assert refused.status_code == 400 and body["code"] == "register_file_invalid"
    assert "Row 2 has a cell" in body["message"] and "SUM" not in body["message"]
    wrong = _upload(admin, b"provider,model\r\nExample Labs,Atlas\r\n", check=True).json()["detail"]
    assert wrong["code"] == "register_file_invalid" and "as in the template" in wrong["message"]
    assert fixture.sql == []


@pytest.mark.parametrize("check", [True, False], ids=["check", "import"])
def test_a_council_members_own_proposal_waits_even_after_a_colleague_saved_it(monkeypatch, check):
    """MG-D6 on the check and on the import that writes (X-134): the write reads the savers itself."""
    fixture = _fixture(monkeypatch)
    fixture.person("platform-admin").post(PATH, {"provider": "Example Labs", "model": "Atlas", "versions": "4.6",
                                                 "platforms": ["local"], "type": "chat", "uses": ["app"]})  # fmt: skip
    rid = next(iter(fixture.table.rows))
    fixture.person("ap-admin").put(f"{PATH}/{rid}", {"provider": "Example Labs", "model": "Atlas", "versions": "4.6",
                                                    "platforms": ["local"], "type": "chat", "uses": ["app"], "note": "x"})  # fmt: skip
    rows = list(fixture.table.rows.values())
    history = [{**rows[0], "proposed_by": "ap-admin"}, {**rows[0], "proposed_by": "platform-admin"}]
    monkeypatch.setattr(fixture.profile.register, "history", lambda register_id: history)
    me = fixture.person("platform-admin")
    name = me.get("/api/me").json()["principal"]
    history[1]["proposed_by"] = name.get("email") or name.get("display_name")
    fixture.sql.clear()
    done = _upload(me, _file(_row(status="allowed", reference="ARB-9", note="x")), check=check).json()
    assert done["rows"][0]["status"] == "to_confirm", done["rows"][0]
    if not check:  # written as an approval to confirm, with no decision recorded for the council member
        written = [s for batch in fixture.sql for s in batch]
        assert written and not [s for s in written if "model_decision" in s]
        assert fixture.table.rows[rid]["status"] == "to_confirm"


def test_a_register_that_cannot_be_written_is_a_notice_and_nothing_is_imported(monkeypatch):
    fixture = _fixture(monkeypatch)

    def down(statements):
        raise RuntimeError("database down")

    monkeypatch.setattr(fixture.services, "execute_all", down)
    refused = _upload(fixture.person("ap-admin"), _file(_row()), check=False)
    assert refused.status_code == 503 and refused.json()["detail"]["code"] == "model_register_unreadable"
    assert "database down" not in refused.text


def test_a_platform_name_with_a_semicolon_is_refused_so_the_file_reads_it_back_as_written():
    form = {"provider": "Example Labs", "model": "Atlas", "versions": "4.6", "platforms": ["local;bedrock"],
            "type": "chat", "uses": ["app"]}  # fmt: skip
    with pytest.raises(RegisterInvalid) as wrong:
        entry_from_form(form, None, [])
    assert "semicolons" in wrong.value.fields["platforms"]


def test_routes_named_template_and_export_are_not_taken_for_an_entry(monkeypatch):
    fixture = _fixture(monkeypatch)
    viewer = fixture.person("ap-viewer")
    assert viewer.get(f"{PATH}/template").status_code == 200 and viewer.get(f"{PATH}/export").status_code == 200
    assert viewer.get(f"{PATH}/rg-none").status_code == 404
