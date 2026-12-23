"""Lifecycle notices of models (MM1, revision 0038): the form's rules, the SQL, the live read and the routes."""

import logging
from dataclasses import replace
from datetime import date, datetime, timezone

import pytest

from lighthouse_poc.config import load_profile
from lighthouse_poc.platform.dialect import DatabricksDialect, PostgresDialect
from lighthouse_poc.platform.live import live_profile
from lighthouse_poc.platform.model_admin import ModelInvalid, catalog_entries
from lighthouse_poc.platform.model_notices import DEPRECATED, RETIRING, ModelNotices, Notice, notice_from_form

LOG = logging.getLogger("test")
DAY = date(2026, 12, 23)
FORM = {
    "kind": "retiring",
    "cutoff_on": "2027-03-31",
    "replacement_key": "alt-qwen-next",
    "source": "https://provider.example/announcements/2026-12",
    "note": "Moves to the next version.",
}


class Table:
    """The current rows ``ModelNotices`` reads."""

    def __init__(self):
        self.rows: dict[str, dict] = {}
        self.down = False

    def query(self, sql):
        if self.down:
            raise RuntimeError("database down")
        assert "is_current = TRUE" in sql
        return list(self.rows.values())

    def put(self, notice: Notice, by="ada"):
        self.rows[notice.model_key] = {
            "model_key": notice.model_key,
            "kind": notice.kind,
            "cutoff_on": notice.cutoff_on.isoformat() if notice.cutoff_on else None,
            "replacement_key": notice.replacement_key,
            "source": notice.source,
            "note": notice.note,
            "edited_by": by,
            "valid_from": "2026-12-23 10:00:00+00",
        }


def _notices(table=None, dialect=None):
    table = table or Table()
    return ModelNotices(table.query, lambda t: f"c.m.{t}", dialect or PostgresDialect(), LOG), table


def _entries():
    return catalog_entries(load_profile("local-postgres"))


def _errors(form, key="medium", notices=None, entries=None):
    with pytest.raises(ModelInvalid) as wrong:
        notice_from_form(form, key, entries or _entries(), notices or {})
    return wrong.value.fields


# ------------------------------------------------------------------ the form
def test_a_complete_form_gives_the_notice():
    notice = notice_from_form(FORM, "medium", _entries(), {})
    assert (notice.model_key, notice.kind, notice.cutoff_on, notice.replacement_key) == (
        "medium",
        RETIRING,
        date(2027, 3, 31),
        "alt-qwen-next",
    )
    assert notice.source == FORM["source"] and notice.note == "Moves to the next version."


def test_a_deprecated_model_needs_no_cutoff_and_no_replacement():
    notice = notice_from_form({"kind": "deprecated"}, "medium", _entries(), {})
    assert (notice.kind, notice.cutoff_on, notice.replacement_key, notice.source, notice.note) == (
        DEPRECATED,
        None,
        None,
        None,
        None,
    )


@pytest.mark.parametrize(
    "change, field",
    [
        ({"kind": "gone"}, "kind"),
        ({"kind": ""}, "kind"),
        ({"cutoff_on": None}, "cutoff_on"),  # retiring needs a day
        ({"cutoff_on": "31/03/2027"}, "cutoff_on"),
        ({"cutoff_on": "2027-02-30"}, "cutoff_on"),
        ({"replacement_key": "medium"}, "replacement_key"),  # the model itself
        ({"replacement_key": "nothing-like-it"}, "replacement_key"),
        ({"replacement_key": "frontier-gpt"}, "replacement_key"),  # unavailable
        ({"replacement_key": "embed-default"}, "replacement_key"),  # another type
        ({"source": "javascript:alert(1)"}, "source"),
        ({"source": "http://provider.example/news"}, "source"),
        ({"source": "HTTP://provider.example/news"}, "source"),
        ({"source": "data:text/html,<b>x</b>"}, "source"),
        ({"source": "ftp://provider.example/news"}, "source"),
        ({"source": "https://"}, "source"),
        ({"source": "https://provider.example/a b"}, "source"),
        ({"source": "x" * 301}, "source"),
        ({"source": "a\x00b"}, "source"),
        ({"note": "x" * 501}, "note"),
        ({"approved": True}, "approved"),
    ],
)
def test_what_is_wrong_is_named_per_field(change, field):
    assert list(_errors({**FORM, **change})) == [field]


def test_a_retired_model_and_a_model_that_ends_too_cannot_take_its_place():
    retired = [replace(e, status="retired") if e.key == "alt-qwen-next" else e for e in _entries()]
    assert "retired" in _errors(FORM, entries=retired)["replacement_key"]
    ending = {"alt-qwen-next": Notice("alt-qwen-next", RETIRING, date(2027, 6, 30))}
    assert "ends too" in _errors(FORM, notices=ending)["replacement_key"]
    deprecated = {"alt-qwen-next": Notice("alt-qwen-next", DEPRECATED)}
    assert notice_from_form(FORM, "medium", _entries(), deprecated).replacement_key == "alt-qwen-next"


@pytest.mark.parametrize(
    "source",
    ["Provider's e-mail of 3 December: model ends", "https://provider.example/news?id=7#end", "Announcement 12/2026"],
)
def test_text_and_https_addresses_are_accepted_as_a_source(source):
    assert notice_from_form({**FORM, "source": source}, "medium", _entries(), {}).source == source


def test_a_notice_whose_cutoff_has_passed_is_shown_as_ended_and_nothing_is_retired():
    late = Notice("medium", RETIRING, date(2026, 12, 22))
    assert late.ended(DAY) and late.as_dict(DAY)["ended"] and late.as_dict(DAY)["days_left"] == -1
    assert not Notice("medium", RETIRING, DAY).ended(DAY)  # the day itself: still ending
    assert not Notice("medium", DEPRECATED, date(2020, 1, 1)).ended(DAY)
    assert next(e for e in _entries() if e.key == "medium").status == "approved"


# ------------------------------------------------------------------ SQL and reading
@pytest.mark.parametrize("dialect", [DatabricksDialect(), PostgresDialect()])
def test_values_are_quoted_and_nothing_is_deleted_in_both_dialects(dialect):
    notices, _ = _notices(dialect=dialect)
    notice = Notice("medium", RETIRING, date(2027, 3, 31), "alt-qwen-next", "it's announced", "o'neil")
    at = datetime(2026, 12, 23, 10, tzinfo=timezone.utc)
    sql = "\n".join(notices.statements(notice, "o'neil", at))
    assert dialect.literal("it's announced") in sql and dialect.literal("o'neil") in sql
    assert dialect.literal(date(2027, 3, 31)) in sql and "DELETE" not in sql
    assert "CAST(NULL AS TIMESTAMP)" in sql  # the first row's open end
    assert "NOT EXISTS" in sql  # re-runnable
    statements = notices.statements(replace(notice, cutoff_on=None), "ada", at)
    assert any("CAST(NULL AS DATE)" in s for s in statements)
    closing = "\n".join(notices.withdraw_statements("medium", at))
    assert "is_current = FALSE" in closing and "DELETE" not in closing and "model_key = 'medium'" in closing


def test_the_notices_in_force_are_read_and_a_table_that_does_not_answer_changes_nothing():
    notices, table = _notices()
    assert notices.get() == {} and notices.in_force() == 0
    table.put(Notice("medium", RETIRING, date(2027, 3, 31), "alt-qwen-next", "https://provider.example/x", "n"))
    table.put(Notice("small", DEPRECATED))
    read = notices.refresh()
    assert read["medium"].cutoff_on == date(2027, 3, 31) and read["small"].cutoff_on is None
    assert read["medium"].edited_by == "ada" and notices.in_force() == 2
    table.down = True
    assert notices.refresh() == read  # the last answer stays


def test_a_profile_with_platform_tables_has_notices_and_one_without_has_none():
    assert live_profile(load_profile("local-postgres"), LOG, sql=(lambda q: [], None)).notices is not None
    plain = load_profile("local")
    assert live_profile(plain, LOG) is plain and plain.notices is None


# ------------------------------------------------------------------ the routes
class Fixture:
    """An app whose notices live in a dict: what the SQL would write is applied from the notice that was given."""

    def __init__(self, monkeypatch):
        from test_access_enforcement import _app as app
        from test_model_admin import _profile

        self.application = app()[0]
        services = self.application.state.services
        profile, _ = _profile()
        self.table = Table()
        self.notices = ModelNotices(self.table.query, lambda t: f"c.m.{t}", PostgresDialect(), LOG)
        services.profile = replace(profile, notices=self.notices)
        self.sql: list[list[str]] = []
        save, withdraw = self.notices.statements, self.notices.withdraw_statements

        def statements(notice, actor, at=None):
            self.table.put(notice, actor)
            return save(notice, actor, at)

        def withdrawn(key, at=None):
            self.table.rows.pop(key, None)
            return withdraw(key, at)

        monkeypatch.setattr(self.notices, "statements", statements)
        monkeypatch.setattr(self.notices, "withdraw_statements", withdrawn)
        monkeypatch.setattr(services, "execute_all", self.sql.append)

    def person(self, who):
        from test_access_enforcement import Person

        person = Person(self.application, who)
        person.put = lambda path, body: person.client.put(  # the shared helper has no PUT
            path, json=body, headers={"x-lighthouse-csrf": person.client.cookies.get("lh_csrf")}
        )
        return person


def test_only_platform_administrators_record_and_withdraw_a_notice(monkeypatch):
    fixture = Fixture(monkeypatch)
    path = "/api/platform/models/medium/notice"
    for who in ("gb-admin", "ap-developer", "ap-viewer", "auditor", "ap-reviewer"):
        person = fixture.person(who)
        assert person.put(path, FORM).status_code == 403, who
        assert person.delete(path).status_code == 403, who
        assert person.get(f"{path}/impact").status_code == 403, who
    assert fixture.sql == [] and fixture.table.rows == {}
    assert fixture.person("platform-admin").put(path, FORM).status_code == 200


def test_a_notice_is_recorded_edited_withdrawn_and_every_role_sees_it(monkeypatch):
    fixture = Fixture(monkeypatch)
    admin, path = fixture.person("platform-admin"), "/api/platform/models/medium/notice"
    shown = lambda who: {
        m["key"]: m["notice"] for m in fixture.person(who).get("/api/platform/models").json()["models"]
    }
    assert shown("ap-viewer")["medium"] is None

    done = admin.put(path, FORM)
    assert done.status_code == 200 and done.json()["notice"]["cutoff_on"] == "2027-03-31"
    for who in ("ap-viewer", "ap-developer", "gb-admin", "platform-admin"):  # everyone who sees the catalog
        notice = shown(who)["medium"]
        assert notice["kind"] == RETIRING and notice["replacement_key"] == "alt-qwen-next" and notice["ended"] is False
        assert notice["edited_by"] and shown(who)["small"] is None
    assert len(fixture.sql) == 1 and "INSERT INTO c.m.model_notice" in "".join(fixture.sql[0])

    assert admin.put(path, FORM).status_code == 200 and len(fixture.sql) == 1  # nothing changed: no new version
    changed = {**FORM, "cutoff_on": "2027-06-30", "note": "Moved by three months."}
    assert admin.put(path, changed).json()["notice"]["cutoff_on"] == "2027-06-30" and len(fixture.sql) == 2

    assert "stops seeing" in admin.get(f"{path}/impact").json()["effects"][0]
    assert admin.delete(path).status_code == 200 and shown("ap-viewer")["medium"] is None and len(fixture.sql) == 3
    assert admin.delete(path).status_code == 200 and len(fixture.sql) == 3  # again, from another window: nothing to do
    assert admin.get(f"{path}/impact").json()["effects"] == []


def test_a_wrong_form_saves_nothing_and_names_the_fields(monkeypatch):
    fixture = Fixture(monkeypatch)
    admin = fixture.person("platform-admin")
    bad = admin.put("/api/platform/models/medium/notice", {**FORM, "source": "javascript:alert(1)", "cutoff_on": None})
    assert bad.status_code == 422 and set(bad.json()["detail"]["fields"]) == {"source", "cutoff_on"}
    assert admin.put("/api/platform/models/nothing/notice", FORM).status_code == 404
    assert fixture.sql == [] and fixture.table.rows == {}


def test_a_notice_is_never_a_retirement(monkeypatch):
    fixture = Fixture(monkeypatch)
    admin = fixture.person("platform-admin")
    admin.put("/api/platform/models/medium/notice", {**FORM, "cutoff_on": "2020-01-01", "replacement_key": None})
    medium = next(m for m in admin.get("/api/platform/models").json()["models"] if m["key"] == "medium")
    assert medium["notice"]["ended"] is True and medium["status"] == "approved"
    assert all("model_catalog" not in "".join(s) for s in fixture.sql)
