"""X-81: a golden dataset edit that fails leaves the records as they were."""

from __future__ import annotations

import json
import logging
from types import SimpleNamespace

import pytest

from lighthouse_poc.api import errors
from lighthouse_poc.dataset_service import DatasetService
from lighthouse_poc.platform.saved_datasets import DatasetChanged, DatasetNotRestored, DatasetNotSaved

NAME = "workspace.s.claim_intake_triage_demo"
VARIABLES = ["claimant_message"]


class Store:
    """A dataset as MLflow keeps it: records merge by their inputs; ``fail`` names the calls that raise."""

    def __init__(self):
        self.rows, self.calls, self.fail, self.half = {}, 0, {}, False
        for letter in ("a", "b", "c"):
            self._put(
                {"inputs": {"claimant_message": letter}, "expectations": {"g": [letter]}, "tags": {"case_id": letter}}
            )

    def _put(self, record):
        for row in self.rows.values():
            if row["inputs"] == record["inputs"]:
                row["expectations"] = {**row["expectations"], **record.get("expectations", {})}
                return
        self.calls += 1
        self.rows[f"r{self.calls}"] = {"dataset_record_id": f"r{self.calls}", "tags": {}, **record}

    def _raise(self, call):
        if self.fail.get(call, 0) > 0:
            self.fail[call] -= 1
            raise RuntimeError(f"{call} failed")

    def delete_records(self, ids):
        self._raise("delete")
        for i in ids:
            self.rows.pop(i, None)  # as MLflow does: an unknown ID deletes nothing, without an error

    def merge_records(self, records):
        if self.half and self.fail.get("merge"):
            self._put(records[0])  # the first record lands, then the write fails
        self._raise("merge")
        for record in records:
            self._put(record)

    def to_df(self):
        return SimpleNamespace(to_dict=lambda orient: [json.loads(json.dumps(r)) for r in self.rows.values()])

    def content(self):
        return sorted(
            json.dumps([r["inputs"], r["expectations"], r["tags"]], sort_keys=True) for r in self.rows.values()
        )


def _service(store, writes):
    api = SimpleNamespace(get_dataset=lambda name: store)
    return DatasetService(
        "workspace",
        "s",
        logging.getLogger("test"),
        lambda sql: [],
        lambda: "7",
        datasets_api=api,
        execute=writes.append,
        change_table="workspace.mkt.eval_dataset_change",
    )


def _edit(service):
    """Change record a, delete record b, add record d."""
    update = {
        "dataset_record_id": "r1",
        "inputs": {"claimant_message": "a"},
        "expectations": {"new": ["x"]},
        "tags": {},
    }
    add = {"inputs": {"claimant_message": "d"}, "expectations": {}, "tags": {"case_id": "d"}}
    return service.edit(NAME, [add], [update], ["r2"], "change a, drop b, add d", VARIABLES)


@pytest.mark.parametrize("call,half", [("delete", False), ("merge", False), ("merge", True)])
def test_a_failed_edit_leaves_the_records_as_they_were(call, half):
    store, writes = Store(), []
    before = store.content()
    store.fail, store.half = {call: 1}, half
    with pytest.raises(DatasetNotSaved):
        _edit(_service(store, writes))
    assert store.content() == before
    assert not writes  # no version is logged for a change that did not happen


def test_the_same_change_saves_on_the_next_try_after_a_reload():
    """Restored records are new ones to the store, so the page reads them again before saving."""
    store, writes = Store(), []
    store.fail = {"merge": 1}
    service = _service(store, writes)
    with pytest.raises(DatasetNotSaved):
        _edit(service)
    ids = {r["inputs"]["claimant_message"]: r["dataset_record_id"] for r in service.records(NAME)}
    update = {"dataset_record_id": ids["a"], "inputs": {"claimant_message": "a"}, "expectations": {"new": ["x"]}}
    service.edit(NAME, [], [update], [ids["b"]], "change a and drop b", VARIABLES)
    rows = {r["inputs"]["claimant_message"]: r["expectations"] for r in store.rows.values()}
    assert rows == {"a": {"new": ["x"]}, "c": {"g": ["c"]}} and len(writes) == 1


def test_a_record_someone_else_added_meanwhile_stays():
    class Busy(Store):
        def merge_records(self, records):
            if self.fail.get("merge"):
                self._put({"inputs": {"claimant_message": "theirs"}, "expectations": {}, "tags": {}})
            super().merge_records(records)

    store = Busy()
    store.fail = {"merge": 1}
    with pytest.raises(DatasetNotSaved):
        _edit(_service(store, []))
    assert sorted(r["inputs"]["claimant_message"] for r in store.rows.values()) == ["a", "b", "c", "theirs"]


def test_records_that_cannot_be_put_back_are_said_to_be_missing():
    store = Store()
    store.fail = {"merge": 2}  # the write, and the restore
    with pytest.raises(DatasetNotRestored):
        _edit(_service(store, []))
    notice = errors.ErrorCatalog().classify(DatasetNotRestored("x"))
    assert notice.code == "dataset_not_restored"
    assert "missing" in notice.message and "Nothing was" not in notice.message


def test_saving_again_without_a_reload_is_refused_and_changes_nothing():
    """The restored records have new IDs: the page's old ones must not end in "saved" with nothing applied."""
    store, writes = Store(), []
    store.fail = {"merge": 1}
    before = store.content()
    service = _service(store, writes)
    with pytest.raises(DatasetNotSaved):
        _edit(service)
    with pytest.raises(DatasetChanged):
        _edit(service)
    assert store.content() == before and not writes


def test_after_a_restore_the_person_is_asked_to_reload():
    store = Store()
    store.fail = {"merge": 1}
    with pytest.raises(DatasetNotSaved) as raised:
        _edit(_service(store, []))
    notice = errors.ErrorCatalog().classify(raised.value)
    assert notice.code == "dataset_edit_undone" and "reload" in notice.action and not notice.retryable
