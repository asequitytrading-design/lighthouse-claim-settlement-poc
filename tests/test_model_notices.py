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


def _errors(form, key="medium", notices=None, entries=None, judge="judge"):
    with pytest.raises(ModelInvalid) as wrong:
        notice_from_form(form, key, entries or _entries(), notices or {}, judge)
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
    assert "notice of its own" in _errors(FORM, notices=ending)["replacement_key"]
    deprecated = {
        "alt-qwen-next": Notice("alt-qwen-next", DEPRECATED)
    }  # the Lead's decision (MM-D9): any notice, not only an ending one
    assert "notice of its own" in _errors(FORM, notices=deprecated)["replacement_key"]
    assert notice_from_form(FORM, "medium", _entries(), {}).replacement_key == "alt-qwen-next"  # no notice: accepted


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
        profile, self.models = _profile()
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
        assert shown(who)["small"] is None
        assert bool(notice["edited_by"]) == (who == "platform-admin")  # who saved it: for people who may edit
    assert len(fixture.sql) == 1 and "INSERT INTO c.m.model_notice" in "".join(fixture.sql[0])

    assert admin.put(path, FORM).status_code == 200 and len(fixture.sql) == 1  # nothing changed: no new version
    changed = {**FORM, "cutoff_on": "2027-06-30", "note": "Moved by three months."}
    assert admin.put(path, changed).json()["notice"]["cutoff_on"] == "2027-06-30" and len(fixture.sql) == 2

    assert "stops seeing" in admin.get(f"{path}/impact").json()["effects"][0]
    assert admin.delete(path).status_code == 200 and shown("ap-viewer")["medium"] is None and len(fixture.sql) == 3
    assert admin.delete(path).status_code == 200 and len(fixture.sql) == 3  # again, from another window: nothing to do
    assert admin.get(f"{path}/impact").json()["effects"] == []


def test_a_replacement_of_the_judges_family_is_refused_for_a_model_that_answers():
    """MM-D9 (ADR-003): small (gpt-oss) is of the family of the default judge (gpt-oss); a judge must not score it."""
    wrong = _errors({**FORM, "replacement_key": "small"})
    assert "family of the judge" in wrong["replacement_key"] and "gpt-oss" in wrong["replacement_key"]
    assert "family of the judge" in _errors({**FORM, "replacement_key": "judge"})["replacement_key"]
    for fine in ("alt-qwen-next", "alt-llama"):  # other families
        assert (
            notice_from_form({**FORM, "replacement_key": fine}, "medium", _entries(), {}, "judge").replacement_key
            == fine
        )
    # without a known judge, or for the judge itself (it does not answer), nothing is compared
    assert (
        notice_from_form({**FORM, "replacement_key": "small"}, "medium", _entries(), {}, None).replacement_key
        == "small"
    )
    assert notice_from_form({"kind": "deprecated", "replacement_key": "small"}, "judge", _entries(), {}, "judge")


def test_a_label_that_looks_like_an_address_says_how_to_write_it_as_text():
    assert "put a space after the colon" in _errors({**FORM, "source": "Ticket:4711"})["source"]
    assert (
        notice_from_form({**FORM, "source": "Ticket: 4711"}, "medium", _entries(), {}, "judge").source == "Ticket: 4711"
    )


def test_notices_of_retired_models_are_not_counted_in_force():
    notices, table = _notices()
    table.put(Notice("small", DEPRECATED))
    table.put(Notice("medium", RETIRING, date(2027, 3, 31)))
    notices.refresh()
    assert notices.in_force() == 2 and notices.in_force(["small"]) == 1 and notices.in_force(["small", "medium"]) == 0


def test_a_strict_read_that_fails_raises_and_is_asked_again():
    notices, table = _notices()
    assert notices.refresh() == {}
    table.put(Notice("medium", DEPRECATED))
    table.down = True
    assert notices.refresh() == {}  # the ordinary read keeps the last answer ...
    with pytest.raises(RuntimeError):
        notices.refresh(strict=True)  # ... a decision does not rest on it
    table.down = False
    assert set(notices.get()) == {"medium"}  # and the next read is made at once, not after the time to live


def test_a_strict_read_never_takes_the_answer_of_a_read_that_failed_while_it_waited():
    """A page load holds the lock and its own read fails (the old value is marked fresh); a withdraw waiting behind it
    must still read, and raise, instead of finding "nothing there" in the old value."""
    import threading
    import time

    from lighthouse_poc.platform.live import Live

    release, loads, result = threading.Event(), [], []

    def load():
        loads.append(1)
        if len(loads) == 1:
            release.wait(5)
        raise RuntimeError("database down")

    live = Live(load, "old", LOG, "t")
    page = threading.Thread(target=live.get)
    page.start()
    while not loads:
        time.sleep(0.01)

    def withdraw():
        try:
            result.append(live.refresh(strict=True))
        except RuntimeError:
            result.append("raised")

    waiting = threading.Thread(target=withdraw)
    waiting.start()
    time.sleep(0.2)  # it waits for the lock
    release.set()
    page.join(5)
    waiting.join(5)
    assert result == ["raised"] and len(loads) == 2  # it made its own read


def test_a_notice_cannot_be_recorded_for_a_retired_model_but_an_existing_one_can_be_changed():
    retired = [replace(e, status="retired") if e.key == "medium" else e for e in _entries()]
    assert "retired model" in _errors({"kind": "deprecated"}, entries=retired)["kind"]
    existing = {"medium": Notice("medium", DEPRECATED)}
    changed = notice_from_form({"kind": "retiring", "cutoff_on": "2027-03-31"}, "medium", retired, existing, "judge")
    assert changed.kind == RETIRING


def test_the_model_key_is_a_field_of_the_log_line():
    import json

    from lighthouse_poc.logging_config import JsonFormatter

    record = logging.LogRecord("t", logging.INFO, __file__, 1, "model_notice_saved", None, None)
    record.model_key = "medium"
    assert json.loads(JsonFormatter().format(record))["attributes"]["lighthouse.model_key"] == "medium"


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


def test_a_read_that_fails_never_reads_as_nothing_to_withdraw_or_nothing_changed(monkeypatch):
    """Another copy of the app recorded a notice; this copy last read none and now cannot read: it says so."""
    fixture = Fixture(monkeypatch)
    admin, path = fixture.person("platform-admin"), "/api/platform/models/medium/notice"
    assert fixture.notices.refresh() == {}  # this copy's last answer: no notice
    fixture.table.put(Notice("medium", RETIRING, date(2027, 3, 31), None, None, None))  # recorded elsewhere
    fixture.table.down = True
    for response in (admin.delete(path), admin.get(f"{path}/impact"), admin.put(path, FORM)):
        assert response.status_code == 503 and response.json()["detail"]["code"] == "model_notices_unreadable"
        assert "database down" not in response.text  # a catalogued notice, never the raw error
    assert fixture.sql == [] and "medium" in fixture.table.rows  # nothing was run, nothing was withdrawn
    fixture.table.down = False
    assert admin.delete(path).status_code == 200 and fixture.table.rows == {} and len(fixture.sql) == 1


def test_a_replacement_of_the_judges_family_is_refused_by_the_route(monkeypatch):
    fixture = Fixture(monkeypatch)
    admin, path = fixture.person("platform-admin"), "/api/platform/models/medium/notice"
    bad = admin.put(path, {**FORM, "replacement_key": "small"})
    assert bad.status_code == 422 and list(bad.json()["detail"]["fields"]) == ["replacement_key"]
    assert fixture.sql == [] and admin.put(path, {**FORM, "replacement_key": "alt-llama"}).status_code == 200


def test_the_list_marks_a_replacement_that_ends_too_or_is_retired(monkeypatch):
    fixture = Fixture(monkeypatch)
    admin, path = fixture.person("platform-admin"), "/api/platform/models"
    assert admin.put(f"{path}/medium/notice", FORM).status_code == 200  # use alt-qwen-next
    shown = lambda: next(m for m in admin.get(path).json()["models"] if m["key"] == "medium")["notice"]
    assert shown()["replacement_ends_on"] is None and shown()["replacement_retired"] is False
    assert admin.put(f"{path}/alt-qwen-next/notice", {"kind": "retiring", "cutoff_on": "2027-02-01"}).status_code == 200
    assert shown()["replacement_key"] == "alt-qwen-next" and shown()["replacement_ends_on"] == "2027-02-01"
    entry = next(e for e in catalog_entries(fixture.application.state.services.profile) if e.key == "alt-qwen-next")
    fixture.models.put(replace(entry, status="retired"))
    fixture.application.state.services.profile.catalog.refresh()
    assert shown()["replacement_retired"] is True


def test_the_kpi_in_the_log_leaves_out_retired_models(monkeypatch, caplog):
    fixture = Fixture(monkeypatch)
    admin, path = fixture.person("platform-admin"), "/api/platform/models"
    assert admin.put(f"{path}/small/notice", {"kind": "deprecated"}).status_code == 200
    profile = fixture.application.state.services.profile
    small = next(e for e in catalog_entries(profile) if e.key == "small")
    fixture.models.put(replace(small, status="retired"))
    profile.catalog.refresh()
    with caplog.at_level(logging.INFO):
        assert admin.put(f"{path}/medium/notice", {**FORM, "replacement_key": None}).status_code == 200
    saved = [r for r in caplog.records if r.getMessage() == "model_notice_saved"]
    assert saved and saved[-1].model_key == "medium" and saved[-1].kpi_value == 1  # small is retired: not counted
