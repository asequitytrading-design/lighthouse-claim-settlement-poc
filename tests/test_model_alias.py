"""Model aliases (ADR-040): rules, the YAML file kept in step with the table, run-time resolution, the page's API."""
import logging

import pytest

from lighthouse_poc.config import load_profile, register_model_resolver
from lighthouse_poc.platform.model_aliases import (AliasInvalid, ModelAliasStore, load_alias_file, write_alias_file)

LOG = logging.getLogger("test")
KEYS = {"small", "medium", "judge"}


class FakeQueries:
    mkt = "lh.mkt"

    class dialect:
        @staticmethod
        def literal(v):
            return "NULL" if v is None else repr(str(v))

    def model_aliases_current(self):
        return "current"

    def model_alias_history(self, key):
        return f"history {key}"


def _store(rows=None, tmp_path=None):
    written = []
    store = ModelAliasStore(lambda sql: list(rows or []), written.append, FakeQueries(), LOG,
                            path=(tmp_path / "model_aliases.yaml") if tmp_path else None)
    return store, written


def test_an_alias_follows_the_rules_of_the_file():
    store, _ = _store([{"model_key": "medium", "alias": "large_balanced", "is_active": True}])
    assert store.validate("small", {"alias": "small_fast", "display_name": " Small ", "description": ""}, KEYS) == {
        "alias": "small_fast", "display_name": "Small", "description": None}
    for alias, reason in (("Bad-Name", "must match"), ("medium", "key of a model"), ("large_balanced", "already the alias of medium")):
        with pytest.raises(AliasInvalid) as err:
            store.validate("small", {"alias": alias}, KEYS)
        assert reason in err.value.fields["alias"]
    with pytest.raises(AliasInvalid):
        store.validate("nope", {"alias": "x_y_z"}, KEYS)
    assert store.resolve("large_balanced") == "medium" and store.resolve("small") is None


def test_the_file_is_rewritten_below_its_header_and_read_back(tmp_path):
    path = tmp_path / "model_aliases.yaml"
    path.write_text("# header kept\nrules:\n  pattern: \"^[a-z_]{3,20}$\"\n\naliases: {}\n")
    write_alias_file({"medium": {"alias": "large_balanced", "display_name": "Qwen: large", "description": None},
                      "small": {"alias": None, "display_name": None, "description": None}}, path)
    text = path.read_text()
    assert text.startswith("# header kept\nrules:") and "small" not in text.split("aliases:")[1]
    pattern, entries = load_alias_file(path)
    assert pattern == "^[a-z_]{3,20}$"
    assert entries == {"medium": {"alias": "large_balanced", "display_name": "Qwen: large", "description": None,
                                  "updated_by": None, "updated_at": None}}


def test_an_edit_writes_a_new_scd2_version_then_the_file(tmp_path):
    (tmp_path / "model_aliases.yaml").write_text("aliases: {}\n")
    store, written = _store([{"model_key": "medium", "alias": "old_name", "display_name": None, "description": None}], tmp_path)
    row, file_status = store.set("medium", {"alias": "large_balanced"}, "p-admin", KEYS)
    assert file_status == "written" and len(written[0]) == 2
    assert written[0][0].startswith("INSERT INTO lh.mkt.model_alias") and "'p-admin'" in written[0][0]
    assert written[0][1].startswith("UPDATE lh.mkt.model_alias SET is_current")
    assert store.set("medium", {"alias": "old_name"}, "p-admin", KEYS)[1] == "unchanged"   # same values: nothing written
    first, _ = _store([], tmp_path)
    sql = first.statements("small", {"alias": "small_fast", "display_name": None, "description": None}, "p-admin")
    assert len(sql) == 1 and "VALUES ('small', 'small_fast'" in sql[0]                     # a model's first row


def test_profile_model_resolves_an_alias_at_run_time():
    profile = load_profile("local", env={})
    register_model_resolver(lambda name: "medium" if name == "large_balanced" else None)
    try:
        assert profile.model("large_balanced") is profile.model("medium")
        with pytest.raises(Exception, match="not defined"):
            profile.model("no_such_alias")
    finally:
        register_model_resolver(lambda name: None)


def test_the_page_lists_models_with_aliases_and_only_admins_edit():
    from tests.test_access_enforcement import Person, _app

    class Fake:
        def __init__(self):
            self.rows = {"medium": {"model_key": "medium", "alias": "large_balanced", "display_name": "Qwen",
                                    "description": None, "updated_by": "p-1", "updated_at": "2026-12-17"}}
            self.saved = []

        def current(self):
            return self.rows

        def resolve(self, name):
            return next((k for k, r in self.rows.items() if r["alias"] == name), None)

        def set(self, key, values, actor, keys, write_file=True):
            self.saved.append((key, values, actor))
            return {**self.rows.get(key, {}), **values}, "written"

        def history(self, key):
            return [self.rows[key]]
    app, _, _ = _app()
    fake = Fake()
    app.state.services._model_aliases = fake
    admin = Person(app, "ap-admin")
    body = admin.get("/api/models/catalog").json()
    medium = next(m for m in body["models"] if m["key"] == "medium")
    assert medium["alias"] == "large_balanced" and medium["status"] and body["can_edit"] is True
    put = lambda person, body: person.client.put("/api/models/catalog/medium", json=body,
                                                 headers={"x-lighthouse-csrf": person.client.cookies.get("lh_csrf")})
    assert put(admin, {"alias": "big_one"}).json()["file"] == "written"
    assert fake.saved[-1][0] == "medium" and fake.saved[-1][2] == "ap.admin@corp.example"   # their login, not an ID or a label
    developer = Person(app, "ap-developer")
    assert developer.get("/api/models/catalog").json()["can_edit"] is False
    assert put(developer, {"alias": "x_y_z"}).status_code == 403
    assert Person(app, "ap-viewer").get("/api/models/catalog").status_code == 403           # not on their page list
    assert admin.get("/api/models/catalog/medium/history").json()["versions"][0]["alias"] == "large_balanced"


def test_the_file_holds_no_e_mail_unless_the_setting_is_on(tmp_path):
    path = tmp_path / "model_aliases.yaml"
    path.write_text("rules:\n  pattern: \"^[a-z][a-z0-9_]{2,59}$\"\n\naliases: {}\n")
    row = {"model_key": "medium", "alias": "large_balanced", "display_name": None, "description": None,
           "updated_by": "ada@example.com", "updated_at": "2026-12-17T10:00:00+00:00"}
    store, _ = _store([row], tmp_path)
    store.export()
    assert "large_balanced" in path.read_text() and "ada@example.com" not in path.read_text()   # the repository stays clean


def test_with_the_setting_on_the_file_shows_who_changed_a_model_and_sync_tells_a_hand_edit_from_another_copy(tmp_path):
    path = tmp_path / "model_aliases.yaml"
    path.write_text("rules:\n  write_changed_by: true\n\naliases: {}\n")
    row = {"model_key": "medium", "alias": "large_balanced", "display_name": None, "description": None,
           "updated_by": "ada@example.com", "updated_at": "2026-12-17T10:00:00+00:00"}
    store, written = _store([row], tmp_path)
    store.export()
    text = path.read_text()
    assert "updated_by: ada@example.com" in text and "updated_at:" in text                  # who, in the file
    assert load_alias_file(path)[1]["medium"]["updated_by"] == "ada@example.com"
    assert store.sync_from_file(KEYS)["unchanged"] == 1 and written == []                   # nothing differs: nothing written

    path.write_text(text.replace("alias: large_balanced", "alias: balanced_large"))         # a hand edit keeps the old name
    store.sync_from_file(KEYS)
    assert "'config sync'" in written[-1][0]

    path.write_text(text.replace("alias: large_balanced", "alias: balanced_large").replace("ada@example.com", "grace@example.com"))
    store.sync_from_file(KEYS)                                                              # another copy: its name is kept
    assert "'grace@example.com'" in written[-1][0]
