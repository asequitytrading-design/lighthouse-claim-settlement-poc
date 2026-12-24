"""US6 (ADR-030): a sample becomes records to review and pick; every save is a version in our own tables."""

import json
import logging
from types import SimpleNamespace

import pytest
from test_access_enforcement import Person, _app
from test_use_cases import _index

from lighthouse_poc import dataset_import as di
from lighthouse_poc.config import load_profile
from lighthouse_poc.exceptions import ConfigurationError
from lighthouse_poc.platform.saved_datasets import (
    DatasetChanged,
    DatasetNotSaved,
    MlflowCopy,
    SavedDatasets,
    keeps_datasets,
)
from lighthouse_poc.prompt_eval import load_records
from lighthouse_poc.rubric import load_spec

LOG = logging.getLogger("test_saved_datasets")
VARS, OUT = ["claimant_message"], ["request_type", "requires_human_review"]


def _record(case, text="Hello", **expected):
    return {
        "inputs": {"claimant_message": text},
        "expectations": {"expected_fields": expected} if expected else {},
        "tags": {"case_id": case},
    }


# ---------------------------------------------------------------- read a sample
def test_a_csv_becomes_records_with_typed_expectations():
    text = (
        "﻿Claimant Message;Request type;expected_requires_human_review;guidelines;notes;id\r\n"
        '"Where is it; please?";status;TRUE;Be polite|No amounts;x;C1\r\n\r\nPay me now;;false;;;\r\n'
    )
    sample = di.read_sample(text)
    roles = di.suggest_roles(sample.columns, VARS, OUT)
    assert roles == {
        "Claimant Message": "input:claimant_message",
        "Request type": "expected:request_type",
        "expected_requires_human_review": "expected:requires_human_review",
        "guidelines": "guidelines",
        "notes": "ignore",
        "id": "case_id",
    }
    first, second = di.build_records(sample, roles)
    assert first == {
        "inputs": {"claimant_message": "Where is it; please?"},
        "tags": {"case_id": "C1"},
        "expectations": {
            "expected_fields": {"request_type": "status", "requires_human_review": True},
            "guidelines": ["Be polite", "No amounts"],
        },
    }
    assert second["expectations"] == {"expected_fields": {"requires_human_review": False}} and second["tags"] == {}


def test_the_one_column_left_is_paired_with_the_one_variable_left():
    assert di.suggest_roles(["text"], VARS, OUT) == {"text": "input:claimant_message"}
    assert di.suggest_roles(["text", "other"], VARS, OUT) == {
        "text": "ignore",
        "other": "ignore",
    }  # a guess would be wrong
    assert di.suggest_roles(["My Question"], [], []) == {"My Question": "input:my_question"}  # no variables defined


@pytest.mark.parametrize(
    "cell, value",
    [("12", 12), ("007", "007"), ("[1, 2]", [1, 2]), ("[broken", "[broken"), ("True", True), ("1e5", "1e5")],
)
def test_expected_cells_are_read_as_the_json_they_are_compared_with(cell, value):
    sample = di.Sample(columns=("a",), rows=({"a": cell},))
    assert di.build_records(sample, {"a": "expected:a"})[0]["expectations"]["expected_fields"]["a"] == value


def test_json_samples_with_and_without_inputs():
    assert di.read_sample('{"inputs": {"a": 1}}\n{"inputs": {"a": 2}}').records[1]["inputs"] == {"a": 2}
    flat = di.read_sample('[{"a": 1}, {"b": [2]}]')
    assert flat.columns == ("a", "b")
    assert [r["inputs"] for r in di.build_records(flat, {"a": "input:a", "b": "input:b"})] == [{"a": 1}, {"b": [2]}]


@pytest.mark.parametrize(
    "text, message",
    [
        ("", "empty"),
        ("a,b", "at least one record"),
        ("a,,c\n1,2,3", "needs a name"),
        ("a,a\n1,2", "same name"),
        ("a,b\n1,2,3", "3 cells"),
        ("a\n" + "x\n" * 501, "At most 500"),
        ('a\n"open', "readable CSV"),
        ("{nope", "Line 1"),
        ("[]", "no records"),
        ("[1]", "not a JSON object"),
        ('{"inputs": 1}', "inputs"),
        ('{"inputs": {}, "tags": [1]}', "tags"),
    ],
)
def test_an_unreadable_sample_says_why(text, message):
    with pytest.raises(ConfigurationError, match=message):
        di.read_sample(text)


def test_two_columns_cannot_fill_the_same_input():
    sample = di.read_sample("a,b\n1,2")
    with pytest.raises(ConfigurationError, match="Two columns"):
        di.build_records(sample, {"a": "input:x", "b": "input:x"})
    with pytest.raises(ConfigurationError, match="Unknown use"):
        di.build_records(sample, {"a": "nonsense"})


# ---------------------------------------------------------------------- review
def test_review_names_what_stops_a_record_and_what_to_look_at():
    records = [
        _record("A", "one", request_type="x"),
        _record("A", "two"),
        _record("B", "one"),
        {"inputs": {"other": "y"}, "expectations": {}, "tags": {}},
        _record("C", "three", colour="red"),
        _record("OLD", "four"),
        _record("D", "old text"),
        _record("E", " "),
    ]
    found = di.review(records, VARS, OUT, existing=[_record("OLD", "old text")])
    errors = [" / ".join(f["errors"]) for f in found]
    assert (
        errors[0] == ""
        and "case_id A" in errors[1]
        and "same inputs as A" in errors[2]
        and "no value for claimant_message" in errors[3]
    )
    assert "already in this dataset" in errors[5] and "already in this dataset" in errors[6] and "empty" in errors[7]
    assert [f["picked"] for f in found] == [True, False, False, False, True, False, False, False]
    assert any("colour" in w for w in found[4]["warnings"]) and any(
        "no expected answer" in w for w in found[1]["warnings"]
    )


def test_missing_case_ids_are_numbered_around_the_ones_in_use():
    named = di.with_case_ids(
        [{"inputs": {}, "tags": {}}, {"inputs": {"case_id": "X"}, "tags": {}}, {"inputs": {}, "tags": {}}],
        ["SAMPLE-001"],
    )
    assert [r["tags"]["case_id"] for r in named] == ["SAMPLE-002", "X", "SAMPLE-003"]


@pytest.mark.parametrize(
    "text, kind",
    [
        ("write to jo@corp.com", "e-mail"),
        ("SSN 123-45-6789", "social security"),
        ("my ID is 123 456 789", "government ID"),
        ("call (212) 634-1234", "phone"),
        ("card 4111 1111 1111 1111", "card"),
        ("write to jo@mail.example.com", None),
        ("claim STD-4471 of 2026-03-01", None),
        ("call 212-555-0134", None),
        ("ref 1234 5678 9012 3456", None),
    ],
)
def test_possible_personal_identifiers_are_not_picked_and_never_repeated(text, kind):
    [found] = di.review([_record("A", text)], VARS, OUT)
    flagged = [w for w in found["warnings"] if "may hold" in w]
    assert bool(flagged) == bool(kind) and found["picked"] == (kind is None)
    if kind:
        assert kind in flagged[0] and text.split()[-1] not in flagged[0].split()


# ------------------------------------------------------------------ the store
class Tables:
    """eval_dataset_change and eval_dataset_snapshot with the store's named queries."""

    def __init__(self):
        self.changes, self.snapshots, self.fail = [], {}, False

    def dataset_saves(self, column, values):
        return lambda: sorted(
            (
                {
                    **c,
                    "saved": len(self.snapshots[k])
                    if (k := (c["dataset_name"], c["dataset_version"])) in self.snapshots
                    else None,
                }
                for c in self.changes
                if c[column] in values
            ),
            key=lambda c: (c["dataset_name"], -c["dataset_version"]),
        )

    def insert_row(self, table, row):
        def run():
            assert table == "eval_dataset_change"
            if any(c["change_id"] == row["change_id"] for c in self.changes):
                raise RuntimeError("duplicate key")
            self.changes.append(dict(row))

        return run

    # SqlSnapshotStore's interface
    def save(self, name, version, records):
        if self.fail:
            return "skipped: down"
        self.snapshots[(name, version)] = json.loads(json.dumps(records))
        return "written"

    def load(self, name, version):
        return self.snapshots.get((name, version))


class Copy:
    def __init__(self):
        self.written = []

    def write(self, name, use_case, records):
        self.written.append((name, use_case, len(records)))
        return "written"


def _store(tables=None, copy=None):
    tables, run = tables or Tables(), lambda statement: statement()
    return SavedDatasets(run, run, lambda: tables, tables, LOG, copy, lambda use_case: "group-benefits"), tables


def test_the_first_save_is_v1_and_every_change_is_the_next_version():
    copy = Copy()
    store, tables = _store(copy=copy)
    made = store.create("intake", "golden", [_record("A", "one"), _record("B", "two")], VARS, "dev")
    assert (made["name"], made["version"], made["mlflow_copy"]) == ("intake_golden", 1, "written")
    ids = {r["tags"]["case_id"]: r["dataset_record_id"] for r in store.records("intake_golden")}
    result = store.edit(
        "intake_golden",
        [_record("C", "three")],
        [{**_record("A", "one, clearer"), "dataset_record_id": ids["A"]}],
        [ids["B"]],
        "Clearer A, B replaced by C",
        VARS,
        "dev",
        base="v1",
    )
    assert (result["version"], result["added"], result["updated"], result["removed"]) == (2, 1, 1, 1)
    assert {r["tags"]["case_id"]: r["inputs"]["claimant_message"] for r in store.records("intake_golden")} == {
        "A": "one, clearer",
        "C": "three",
    }
    assert len(store.snapshot("intake_golden", "v1")) == 2  # v1 is untouched
    difference = store.diff("intake_golden", "v1", "v2")
    assert [[r["key"] for r in difference[k]] for k in ("added", "removed", "changed")] == [["C"], ["B"], ["A"]]
    assert [v["version"] for v in store.versions("intake_golden")] == [2, 1] and copy.written[-1] == (
        "intake_golden",
        "intake",
        2,
    )
    [listed] = store.list(["intake", "other"])
    assert listed["golden"] and (listed["version"], listed["records"], listed["use_case"]) == ("v2", 2, "intake")
    assert {c["org_id"] for c in tables.changes} == {"group-benefits"}


def test_a_change_to_an_older_version_is_refused():
    store, _ = _store()
    store.create("intake", "golden", [_record("A", "one")], VARS)
    store.add("intake_golden", [_record("B", "two")], VARS, base="v1")
    for change in (
        lambda: store.add("intake_golden", [_record("C", "three")], VARS, base="v1"),
        lambda: store.edit("intake_golden", [], [], ["gone"], "Remove a case", VARS),
    ):
        with pytest.raises(DatasetChanged):
            change()
    assert len(store.versions("intake_golden")) == 2


def test_two_people_saving_at_once_do_not_overwrite_each_other():
    store, tables = _store()
    store.create("intake", "golden", [_record("A", "one")], VARS)
    stale = [tables.dataset_saves("dataset_name", ["intake_golden"])()]
    store.add("intake_golden", [_record("B", "two")], VARS)
    real = store._query
    store._query = lambda statement, n=[0]: (n.__setitem__(0, n[0] + 1), stale[0] if n[0] <= 2 else real(statement))[
        1
    ]  # reads from before the save
    with pytest.raises(DatasetChanged):
        store.add("intake_golden", [_record("C", "three")], VARS)
    store._query = real
    assert {r["tags"]["case_id"] for r in store.records("intake_golden")} == {"A", "B"}


def test_an_interrupted_save_is_never_used_and_its_number_is_skipped():
    store, tables = _store()
    store.create("intake", "golden", [_record("A", "one")], VARS)
    tables.fail = True
    with pytest.raises(DatasetNotSaved):
        store.add("intake_golden", [_record("B", "two")], VARS)
    tables.fail = False
    assert len(store.records("intake_golden")) == 1 and store.golden_status("intake")["version"] == "v1"
    assert store.add("intake_golden", [_record("B", "two")], VARS)["version"] == 3
    assert [v["version"] for v in store.versions("intake_golden")] == [3, 1]


@pytest.mark.parametrize(
    "records, message",
    [
        ([_record("A", "one"), _record("A", "two")], "case_id A"),
        ([_record("A", "one"), _record("B", "one")], "same inputs"),
        ([], "1 to"),
        ([{"inputs": {"x": 1}, "tags": {}}], "missing inputs"),
    ],
)
def test_records_that_would_be_lost_or_unusable_are_refused(records, message):
    store, tables = _store()
    with pytest.raises(ConfigurationError, match=message):
        store.create("intake", "golden", records, VARS)
    assert tables.changes == []


def test_the_mlflow_copy_is_replaced_and_its_failure_never_undoes_a_save():
    calls = []
    dataset = SimpleNamespace(
        name="d",
        dataset_id="1",
        to_df=lambda: SimpleNamespace(to_dict=lambda o: [{"dataset_record_id": "old"}]),
        delete_records=lambda ids: calls.append(("delete", ids)),
        merge_records=lambda r: calls.append(("merge", r)),
    )
    api = SimpleNamespace(search_datasets=lambda experiment_ids: [dataset], get_dataset=lambda dataset_id: dataset)
    assert (
        MlflowCopy(lambda u: "7", LOG, api).write("d", "intake", [{**_record("A"), "dataset_record_id": "x"}])
        == "written"
    )
    assert calls == [
        ("delete", ["old"]),
        ("merge", [{"inputs": {"claimant_message": "Hello"}, "tags": {"case_id": "A"}}]),
    ]
    assert "no experiment" in MlflowCopy(lambda u: None, LOG, api).write("d", "intake", [])
    broken = MlflowCopy(lambda u: "7", LOG, SimpleNamespace(search_datasets=lambda **k: 1 / 0))
    store, _ = _store(copy=broken)
    assert store.create("intake", "golden", [_record("A")], VARS)["mlflow_copy"].startswith("skipped")
    assert len(store.records("intake_golden")) == 1


def test_an_evaluation_uses_the_saved_version_and_the_seed_until_one_exists():
    spec = load_spec("claim_intake_triage")
    store, _ = _store()
    golden = store.golden_name(spec.name)
    records, label = load_records(spec, golden=golden, saved=store)
    assert len(records) == 11 and label == "golden.jsonl"
    store.create(spec.name, "golden", [_record("A", "one")], VARS)
    records, label = load_records(spec, golden=golden, saved=store)
    assert len(records) == 1 and label == f"mlflow:{golden}#{store.versions(golden)[0]['digest']}"
    assert load_records(spec, f"mlflow:{golden}", saved=store)[1] == label


def test_a_name_that_belongs_to_another_use_case_is_not_its_golden_set():
    """ "intake" + "triage_golden" reads like the golden set of intake_triage."""
    store, _ = _store()
    store.create("intake", "triage_golden", [_record("A")], VARS)
    assert (
        store.current("intake_triage_golden", "intake_triage") is None
        and not store.golden_status("intake_triage")["adopted"]
    )


def test_the_profile_chooses_the_store():
    assert keeps_datasets(load_profile("local-postgres", env={})) and not keeps_datasets(load_profile("local", env={}))


# -------------------------------------------------------------------------- API
def _client_app(mode="enforce"):
    index, table = _index()
    app, runtime, _ = _app(mode, experiments=index)
    store, tables = _store()
    app.state.services.catalog._datasets_service = store
    table.rows.append(
        {
            "use_case_id": "dental_letters",
            "experiment_id": "5",
            "managed": True,
            "org_id": "group-benefits",
            "label": None,
            "variables": '["letter"]',
            "output_fields": '["reply"]',
            "gate_settings": "{}",
        }
    )
    runtime.store.assign_resource("usecase", "dental_letters", "group-benefits", None)
    return app, store


NEW = {
    "use_case": "dental_letters",
    "name": "golden",
    "records": [{"inputs": {"letter": "Hi"}, "tags": {"case_id": "L1"}}],
}


def test_upload_review_save_and_change_a_dataset_of_a_use_case_made_in_the_app():
    app, store = _client_app()
    dev = Person(app, "gb-developer", "group-benefits")
    shown = dev.post(
        "/api/datasets/preview", {"use_case": "dental_letters", "text": "letter,reply\nHi,ok\nHi,ok\n"}
    ).json()
    assert shown["roles"] == {"letter": "input:letter", "reply": "expected:reply"} and [
        r["picked"] for r in shown["records"]
    ] == [True, False]
    assert store.list(["dental_letters"]) == []  # a preview stores nothing
    made = dev.post("/api/datasets", {**NEW, "records": [shown["records"][0]["record"]], "note": "First cases"}).json()
    assert made["name"] == "dental_letters_golden" and made["version"] == 1
    listing = dev.get("/api/datasets").json()
    assert [d["name"] for d in listing["datasets"]] == ["dental_letters_golden"]
    assert [u["name"] for u in listing["use_cases"]] == ["dental_letters"]
    again = dev.post(
        "/api/datasets/preview", {"use_case": "dental_letters", "text": "letter\nHi\n", "dataset": made["name"]}
    ).json()
    assert "already in this dataset" in again["records"][0]["errors"][0]
    added = dev.post(
        f"/api/datasets/{made['name']}/records",
        {"records": [{"inputs": {"letter": "Two"}, "tags": {"case_id": "L2"}}], "base_version": "v1"},
    )
    assert added.json()["version"] == 2
    late = dev.post(
        f"/api/datasets/{made['name']}/changes", {"note": "Remove one", "delete": ["x"], "base_version": "v1"}
    )
    assert late.status_code == 409 and late.json()["detail"]["code"] == "dataset_changed"


def test_another_organization_sees_and_changes_nothing():
    app, store = _client_app()
    Person(app, "gb-developer", "group-benefits").post("/api/datasets", NEW)
    other = Person(app, "ap-developer")
    assert all(d["name"] != "dental_letters_golden" for d in other.get("/api/datasets").json()["datasets"])
    assert "dental_letters" not in [u["name"] for u in other.get("/api/datasets").json()["use_cases"]]
    assert other.get("/api/datasets/dental_letters_golden").status_code in (403, 404)
    assert other.post("/api/datasets/dental_letters_golden/records", {"records": NEW["records"]}).status_code in (
        403,
        404,
    )
    for path, body in (
        ("/api/datasets", {**NEW, "name": "mine"}),
        ("/api/datasets/preview", {"use_case": "dental_letters", "text": "a\nb"}),
        ("/api/datasets/preview", {"use_case": "intake_triage", "text": "a\nb", "dataset": "dental_letters_golden"}),
    ):
        assert other.post(path, body).status_code == 400
    assert len(store.list(["dental_letters"])) == 1


def test_a_viewer_cannot_upload_and_names_cannot_collide():
    app, store = _client_app()
    assert (
        Person(app, "ap-viewer")
        .post("/api/datasets/preview", {"use_case": "intake_triage", "text": "a\nb"})
        .status_code
        == 403
    )
    dev = Person(app, "ap-developer")
    case = {"inputs": {"case": "x"}, "tags": {"case_id": "1"}}
    seeded = dev.post("/api/datasets", {"use_case": "intake_triage", "name": "golden", "records": [case]})
    assert seeded.status_code == 400 and "adopt" in seeded.text
    assert (
        dev.post("/api/datasets", {"use_case": "intake_triage", "name": "extra", "records": [case, case]}).status_code
        == 400
    )
    assert (
        dev.post("/api/datasets", {"use_case": "intake_triage", "name": "extra", "records": [case]}).status_code == 200
    )
    assert store.use_case_of("intake_triage_extra", ["intake_triage"]) == "intake_triage"
