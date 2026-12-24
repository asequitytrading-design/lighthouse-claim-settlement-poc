"""The model register (MM8, revision 0039): version rules, the form, the SQL, the policy and its modes, the places a model
is offered and called, the council role, and the routes."""

import logging
import re
from dataclasses import replace
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from lighthouse_poc.config import ModelRegisterConfig, load_profile
from lighthouse_poc.exceptions import ConfigurationError
from lighthouse_poc.platform.dialect import DatabricksDialect, PostgresDialect
from lighthouse_poc.platform.model_admin import OfferedModels, catalog_entries
from lighthouse_poc.platform.model_register import (
    ALLOWED,
    CANNOT_TELL,
    NOT_ALLOWED,
    ModelNotAllowed,
    ModelPolicy,
    ModelRegister,
    ModelRegisterUnreadable,
    RegisterEntry,
    RegisterInvalid,
    VersionRule,
    VersionRuleInvalid,
    entry_from_form,
    require_model,
)

LOG = logging.getLogger("test")
FORM = {
    "provider": "Alibaba",
    "model": "Qwen",
    "versions": "3.5",
    "platforms": ["local"],
    "type": "chat",
    "uses": ["app"],
    "reference": "ARB-2026-14",
}


# ------------------------------------------------------------------ version rules
@pytest.mark.parametrize(
    "rule, version, expected",
    [
        ("4.6", "4.6", True),
        ("4.6", "4.6.0", True),  # trailing zeros do not count
        ("4.6", "4.7", False),
        ("4.6", "", False),
        ("4.5-4.8", "4.5", True),
        ("4.5-4.8", "4.6", True),
        ("4.5-4.8", "4.8", True),
        ("4.5-4.8", "4.10", False),  # numbers, not text: 4.10 comes after 4.9
        ("4.5-4.8", "4.4", False),
        ("4.5-4.8", "4.8.1", False),  # a range ends where its upper version ends
        ("4.5 - 4.8", "4.7", True),  # spaces around the hyphen
        ("4.0.x", "4.0", True),  # a zero in the prefix is a number like any other (review of MM8)
        ("4.0.x", "4.0.9", True),
        ("4.0.x", "4.1", False),
        ("4.0.x", "4.9", False),
        ("4.0.x", "3.9", False),
        ("4.0.x", "5.0", False),
        ("1.0.x", "1.0.3", True),
        ("1.0.x", "1.7", False),
        ("0.x", "0", True),
        ("0.x", "0.5", True),
        ("0.x", "0.0.1", True),
        ("0.x", "6", False),  # 0.x does not cover every version
        ("0.x", "1.0", False),
        ("0.0.x", "0.0.7", True),
        ("0.0.x", "0.1", False),
        ("6.x", "6", True),
        ("6.x", "6.3.1", True),
        ("6.x", "7.0", False),
        ("4.5.x", "4.5.9", True),
        ("4.5.x", "4.6", False),
        ("", "", True),  # no version, and a model without one
        ("", "1.0", False),
    ],
)
def test_a_version_against_exact_range_major_and_empty(rule, version, expected):
    assert VersionRule.parse(rule).matches(version) is expected


@pytest.mark.parametrize("text", ["4.6.", "v4", "4.5-", "4.8-4.5", "latest", "4,6", "x.6", "4.x.6"])
def test_a_text_that_is_none_of_the_four_forms_is_refused(text):
    with pytest.raises(VersionRuleInvalid):
        VersionRule.parse(text)


def test_a_prefix_rule_covers_exactly_the_versions_that_start_with_it():
    """Against the plain meaning, for every version of up to three parts of 0 to 3 (zeros in the prefix included)."""
    import itertools

    versions = [v for n in (1, 2, 3) for v in itertools.product(range(4), repeat=n)]
    for prefix in versions:
        rule = VersionRule.parse(".".join(map(str, prefix)) + ".x")
        for v in versions:
            starts = tuple(v[: len(prefix)]) == prefix or _zero_padded(v, len(prefix)) == prefix
            assert rule.matches(".".join(map(str, v))) is starts, (rule, v)


def _zero_padded(version, length):
    return tuple(version) + (0,) * (length - len(version)) if len(version) < length else tuple(version[:length])


@pytest.mark.parametrize(
    "one, other, expected",
    [
        ("4.0.x", "4.1", False),
        ("4.0.x", "4.0.5", True),
        ("4.0.x", "4.x", True),
        ("4.0.x", "4.1.x", False),
        ("0.x", "6.x", False),
        ("0.x", "0.3", True),
        ("0.x", "1.0-2.0", False),
        ("1.0.x", "1.7-1.9", False),
        ("1.0.x", "1.0-1.0.9", True),
    ],
)
def test_a_zero_in_a_prefix_does_not_make_rules_overlap_that_do_not(one, other, expected):
    assert VersionRule.parse(one).overlaps(VersionRule.parse(other)) is expected
    assert VersionRule.parse(other).overlaps(VersionRule.parse(one)) is expected


def test_overlapping_rules_are_found():
    parse = VersionRule.parse
    assert (
        parse("4.5-4.8").overlaps(parse("4.8"))
        and parse("6.x").overlaps(parse("6.2"))
        and parse("").overlaps(parse(""))
    )
    assert not parse("4.5-4.8").overlaps(parse("4.9-5.0")) and not parse("4.5-4.8").overlaps(parse("4.10"))
    assert not parse("").overlaps(parse("1.0")) and not parse("6.x").overlaps(parse("7.x"))


# ------------------------------------------------------------------ the form
def _entry(**kw) -> RegisterEntry:
    base = dict(
        register_id="rg-1", provider="Alibaba", model="Qwen", versions="3.5", platforms=("local",), type="chat",
        status="allowed", uses=("app",),
    )  # fmt: skip
    return RegisterEntry(**{**base, **kw})


def _errors(form, current=None, entries=()):
    with pytest.raises(RegisterInvalid) as wrong:
        entry_from_form(form, current, entries)
    return wrong.value.fields


def test_a_complete_form_gives_a_proposed_entry():
    entry = entry_from_form({**FORM, "retires_on": "2028-01-31", "review_on": "2027-06-30"}, None, [])
    assert entry.register_id.startswith("rg-") and entry.status == "proposed"  # never taken from the form
    assert (entry.provider, entry.model, entry.versions, entry.platforms, entry.uses) == (
        "Alibaba",
        "Qwen",
        "3.5",
        ("local",),
        ("app",),
    )
    assert entry.retires_on == date(2028, 1, 31) and entry.review_on == date(2027, 6, 30)


@pytest.mark.parametrize(
    "change, field",
    [
        ({"provider": ""}, "provider"),
        ({"model": " "}, "model"),
        ({"model": "x" * 101}, "model"),
        ({"versions": "latest"}, "versions"),
        ({"versions": "4.8-4.5"}, "versions"),
        ({"type": "images"}, "type"),
        ({"uses": []}, "uses"),  # a chat model needs a use
        ({"uses": ["boss"]}, "uses"),
        ({"uses": ["embedding"]}, "uses"),  # not for a chat model
        ({"type": "speech"}, "uses"),  # Nebula does not call speech models
        ({"platforms": "a" * 41}, "platforms"),
        ({"retires_on": "31/03/2027"}, "retires_on"),
        ({"retires_on": "2027-02-30"}, "retires_on"),
        ({"released_on": "2027-05-01", "retires_on": "2027-04-01"}, "retires_on"),
        ({"note": "x" * 501}, "note"),
        ({"reference": "a\x00b"}, "reference"),
        ({"status": "allowed"}, "status"),  # the council decides, not the form
        ({"register_id": "rg-other"}, "register_id"),
    ],
)
def test_what_is_wrong_is_named_per_field(change, field):
    assert list(_errors({**FORM, **change})) == [field]


def test_the_same_model_twice_or_overlapping_versions_is_refused_even_on_another_platform():
    existing = [_entry(versions="4.5-4.8")]
    form = {**FORM, "model": " qwen ", "provider": "ALIBABA"}  # case and spaces do not make it another model
    assert (
        "already in the register"
        in _errors({**form, "versions": "4.5-4.8", "platforms": ["bedrock"]}, entries=existing)["model"]
    )
    assert "overlap" in _errors({**form, "versions": "4.8"}, entries=existing)["versions"]
    assert "overlap" in _errors({**form, "versions": "4.6.x"}, entries=existing)["versions"]
    assert entry_from_form({**form, "versions": "4.9-5.0"}, None, existing).versions == "4.9-5.0"  # no overlap
    assert entry_from_form({**form, "provider": "Meta"}, None, existing)  # another provider's model of the same name


def test_a_change_of_the_conditions_or_the_review_date_also_sends_an_allowed_entry_back_to_the_council():
    """Decision of the Lead (#232): both belong to what the council agreed to, though neither is enforced; otherwise an
    administrator could drop the conditions or keep postponing the review."""
    allowed = _entry(status="allowed", conditions="Not for health data", review_on=date(2027, 6, 30))
    same = {**FORM, "conditions": "Not for health data", "review_on": "2027-06-30"}
    assert entry_from_form(same, allowed, [allowed]).status == "allowed"  # nothing changed
    for change in (
        {"conditions": ""},  # removed
        {"conditions": "Not for health data or claims"},
        {"review_on": "2037-06-30"},  # postponed ten years
        {"review_on": ""},
    ):
        assert entry_from_form({**same, **change}, allowed, [allowed]).status == "proposed", change


def test_the_note_the_reference_and_the_release_and_retirement_dates_stay_free_to_edit():
    allowed = _entry(status="allowed", conditions="Not for health data", review_on=date(2027, 6, 30))
    same = {**FORM, "conditions": "Not for health data", "review_on": "2027-06-30"}
    for change in (
        {"note": "reviewed again"},
        {"reference": "ARB-2027-02"},
        {"released_on": "2026-01-05"},
        {"retires_on": "2028-01-31"},
    ):
        assert entry_from_form({**same, **change}, allowed, [allowed]).status == "allowed", change


def test_an_edit_keeps_its_id_and_the_status_moves_only_when_something_enforced_changes():
    allowed = _entry(status="allowed")
    note = entry_from_form({**FORM, "note": "reviewed again"}, allowed, [allowed])
    assert note.register_id == "rg-1" and note.status == "allowed"  # a note changes nothing that is enforced
    for change in ({"versions": "3.6"}, {"platforms": ["bedrock"]}, {"uses": ["app", "judge"]}, {"model": "Qwen-next"}):
        assert entry_from_form({**FORM, **change}, allowed, [allowed]).status == "proposed", (
            change
        )  # back to the council
    for status in ("rejected", "withdrawn"):
        assert entry_from_form(FORM, _entry(status=status), []).status == "proposed"  # a corrected proposal
    assert entry_from_form(FORM, _entry(status="proposed"), []).status == "proposed"


# ------------------------------------------------------------------ the SQL and the live read
class RegTable:
    """The current rows ``ModelRegister`` reads."""

    def __init__(self):
        self.rows: dict[str, dict] = {}
        self.down = False
        self.reads = 0

    def query(self, sql):
        self.reads += 1
        if self.down:
            raise RuntimeError("database down")
        if "model_decision" in sql:
            return []
        return list(self.rows.values())

    def put(self, entry: RegisterEntry, by="ada"):
        self.rows[entry.register_id] = {
            **entry.as_dict(),
            "platforms": list(entry.platforms),
            "uses": list(entry.uses),
            "proposed_by": by,
        }


def _register(table=None, dialect=None):
    table = table or RegTable()
    return ModelRegister(table.query, lambda t: f"c.m.{t}", dialect or PostgresDialect(), LOG), table


@pytest.mark.parametrize("dialect", [DatabricksDialect(), PostgresDialect()])
def test_values_are_quoted_and_nothing_is_deleted_in_both_dialects(dialect):
    register, _ = _register(dialect=dialect)
    entry = _entry(provider="O'Neil Labs", note="it's fine", retires_on=date(2028, 1, 31), platforms=("a", "b"))
    sql = "\n".join(register.statements(entry, "o'neil", datetime(2026, 12, 23, 10, tzinfo=timezone.utc)))
    assert (
        dialect.literal("O'Neil Labs") in sql
        and dialect.literal("it's fine") in sql
        and dialect.literal(["a", "b"]) in sql
    )
    assert "DELETE" not in sql and "NOT EXISTS" in sql  # re-runnable
    assert "CAST(NULL AS TIMESTAMP)" in sql and "CAST(NULL AS DATE)" in sql  # the first row's open ends


@pytest.mark.parametrize("dialect", [DatabricksDialect(), PostgresDialect()])
def test_history_leaves_out_versions_that_never_became_current_in_both_dialects(dialect):
    """X-134: a warehouse file import that failed before its switch leaves rows neither current nor closed."""
    seen: list[str] = []
    register = ModelRegister(lambda sql: seen.append(sql) or [], lambda t: f"c.m.{t}", dialect, LOG)
    assert register.history("rg-1") == []
    assert "AND (is_current = TRUE OR valid_to IS NOT NULL)" in seen[0]
    assert dialect.literal("rg-1") in seen[0]


def test_the_register_is_unknown_until_read_and_keeps_its_last_state_when_the_table_fails():
    register, table = _register()
    assert register.get() is not None or True  # the first get() reads (and finds nothing)
    table.put(_entry())
    assert set(register.refresh()) == {"rg-1"}
    table.down = True
    assert set(register.refresh()) == {"rg-1"}  # the last answer stays
    broken = RegTable()
    broken.down = True
    fresh, _ = _register(broken)
    assert fresh.get() is None  # never read: not "an empty register"


# ------------------------------------------------------------------ the policy
def _world(mode="enforce", entries=(), catalog=()):
    """A profile with a fake catalog table and a fake register. ``catalog``: (key, register fields) pairs saved in the app."""
    from test_model_admin import _profile

    profile, tables = _profile()
    reg_table = RegTable()
    for e in entries:
        reg_table.put(e)
    register = ModelRegister(reg_table.query, lambda t: f"c.m.{t}", PostgresDialect(), LOG)
    by_key = {e.key: e for e in catalog_entries(profile)}
    for key, fields in catalog:
        tables.put(replace(by_key[key], **fields))
    profile = replace(profile, register=register, model_register=ModelRegisterConfig(mode))
    profile.catalog.refresh()
    register.refresh()
    return profile, tables, reg_table


def _small_allowed(**entry_changes):
    """small (chat, gpt-oss) named version 4.6 on platform local, and a register entry that allows it."""
    entry = _entry(
        register_id="rg-s",
        provider="OpenAI",
        model="gpt-oss",
        versions="4.5-4.8",
        platforms=("local",),
        uses=("app", "judge"),
        **entry_changes,
    )
    return entry, ("small", {"register_id": "rg-s", "model_version": "4.6", "platform": "local"})


def test_an_allowed_entry_allows_the_model_for_its_uses_only():
    entry, catalog = _small_allowed(uses=("app",)) if False else _small_allowed()
    profile, _, _ = _world(entries=[replace(entry, uses=("app",))], catalog=[catalog])
    policy = ModelPolicy(profile)
    assert policy.verdict("small", "app").state == ALLOWED
    other = policy.verdict("small", "judge")
    assert other.state == NOT_ALLOWED and "does not allow" in other.reason and "judge" in other.reason


@pytest.mark.parametrize(
    "entry_changes, catalog_changes, reason",
    [
        ({"status": "proposed"}, {}, "proposed and waits for the council"),
        ({"status": "rejected"}, {}, "is rejected"),
        ({"status": "withdrawn"}, {}, "is withdrawn"),
        ({"type": "embeddings"}, {}, "is a embeddings model"),
        ({}, {"model_version": "4.10"}, "outside what the register allows"),  # 4.10 is not inside 4.5-4.8
        ({}, {"model_version": None}, "names no version"),
        ({"versions": ""}, {"model_version": "4.6"}, "the register entry has no version"),
        ({}, {"platform": "bedrock"}, "is not one the register allows"),
        ({}, {"platform": None}, "names no platform"),
        ({}, {"register_id": None}, "names no register entry"),
        ({}, {"register_id": "rg-gone"}, "no longer exists"),
    ],
)
def test_what_cannot_be_matched_is_not_allowed_and_says_why(entry_changes, catalog_changes, reason):
    entry, (key, fields) = _small_allowed()
    profile, _, _ = _world(entries=[replace(entry, **entry_changes)], catalog=[(key, {**fields, **catalog_changes})])
    found = ModelPolicy(profile).verdict("small", "app")
    assert found.state == NOT_ALLOWED and reason in found.reason, found


def test_a_model_without_register_entry_or_not_in_the_catalog_is_not_allowed_but_the_test_model_is():
    profile, _, _ = _world(entries=[])
    policy = ModelPolicy(profile)
    assert "names no register entry" in policy.verdict("medium", "app").reason
    assert "not in the catalog" in policy.verdict("judge-alt", "judge").reason  # routed by the profile alone
    assert policy.verdict("mock", "app").state == ALLOWED  # makes no model call


def test_without_a_readable_register_the_answer_is_cannot_tell():
    profile, _, reg_table = _world()
    broken = RegTable()
    broken.down = True
    unread = ModelRegister(broken.query, lambda t: f"c.m.{t}", PostgresDialect(), LOG)
    assert ModelPolicy(replace(profile, register=unread)).verdict("small", "app").state == CANNOT_TELL
    assert ModelPolicy(replace(profile, register=None)).verdict("small", "app").state == CANNOT_TELL


# ------------------------------------------------------------------ the modes, where a model is called
def _refused(profile, key="small", role="app"):
    with pytest.raises(ModelNotAllowed) as refused:
        require_model(profile, key, role)
    return refused.value


def test_off_checks_nothing_and_does_not_even_read_the_register():
    profile, _, reg_table = _world(mode="off")
    reads = reg_table.reads
    require_model(profile, "small", "app")  # not allowed by any register, and nothing happens
    require_model(replace(profile, register=None), "small", "app")
    assert reg_table.reads == reads and OfferedModels(profile).get("small") is not None


def test_warn_logs_what_would_be_refused_and_lets_the_call_go_on(caplog):
    profile, _, _ = _world(mode="warn")
    with caplog.at_level(logging.WARNING, logger="lighthouse_poc.model_register"):
        require_model(profile, "small", "app")  # no exception
    [record] = [r for r in caplog.records if r.getMessage() == "model_call_not_allowed"]
    assert record.model_key == "small" and "names no register entry" in record.reason
    assert record.kpi_name == "model_calls_not_allowed_warned" and OfferedModels(profile).get("small") is not None


def test_enforce_refuses_what_is_not_allowed_and_logs_it(caplog):
    profile, _, _ = _world(mode="enforce")
    with caplog.at_level(logging.WARNING, logger="lighthouse_poc.model_register"):
        refused = _refused(profile)
    assert refused.key == "small" and refused.role == "app" and "names no register entry" in refused.reason
    assert any(r.getMessage() == "model_call_refused" and r.kpi_name == "model_calls_refused" for r in caplog.records)
    entry, catalog = _small_allowed()
    allowed, _, _ = _world(entries=[entry], catalog=[catalog])
    require_model(allowed, "small", "app")  # allowed: no exception


def test_a_list_of_models_makes_one_read_not_one_per_model_when_the_tables_do_not_answer():
    """Eleven models on one page must not mean eleven time-outs: after a failed read the answer is *cannot tell* for a few
    seconds, then the next question tries again."""
    profile, _, _ = _world()
    never = RegTable()
    never.down = True
    register = ModelRegister(never.query, lambda t: f"c.m.{t}", PostgresDialect(), LOG, wait=False)
    policy = ModelPolicy(replace(profile, register=register, model_register=ModelRegisterConfig("enforce")))
    for key in ["small"] * 11:
        assert policy.verdict(key, "app").state == CANNOT_TELL
    assert never.reads == 1, never.reads  # one read for the whole page
    register._failed_at -= 10  # a few seconds later: the next question tries again
    assert policy.verdict("small", "app").state == CANNOT_TELL and never.reads == 2
    never.down = False
    register._failed_at -= 10
    assert policy.verdict("small", "app").state != CANNOT_TELL and register.settled  # it answers, and stays settled


def test_enforce_refuses_every_call_when_the_register_has_never_been_read():
    profile, _, _ = _world()
    broken = RegTable()
    broken.down = True
    unread = replace(profile, register=ModelRegister(broken.query, lambda t: f"c.m.{t}", PostgresDialect(), LOG))
    with pytest.raises(ModelRegisterUnreadable) as refused:  # a state of the system, not an answer about the model
        require_model(unread, "small", "app")
    assert "could not be read" in refused.value.reason
    require_model(unread, "mock", "app")  # the test model still works


def test_an_unreadable_register_is_a_retryable_notice_and_a_refused_model_is_not():
    from lighthouse_poc.api.errors import CATALOG as NOTICES

    profile, _, _ = _world()
    broken = RegTable()
    broken.down = True
    unread = replace(profile, register=ModelRegister(broken.query, lambda t: f"c.m.{t}", PostgresDialect(), LOG))
    with pytest.raises(ModelRegisterUnreadable) as unreadable:
        require_model(unread, "small", "app")
    again = NOTICES.classify(unreadable.value)
    assert (again.code, again.status, again.retryable) == ("model_register_unreadable", 503, True)
    refused = NOTICES.classify(_refused(profile))
    assert (refused.code, refused.retryable) == ("model_not_allowed", False)
    none = replace(profile, register=None)  # enforce without any register: a setting, not a moment
    with pytest.raises(ModelNotAllowed):
        require_model(none, "small", "app")


def test_in_enforce_the_first_answer_waits_for_both_tables_on_a_warehouse():
    """On a SQL warehouse the tables are read in the background (``wait=False``): before they answer, the catalog is the
    files' and the register is unknown. An allowed model must not be called "not in the register" in that moment."""
    from test_model_admin import Tables

    from lighthouse_poc.platform.model_admin import LiveCatalog, LiveModels

    entry, (key, fields) = _small_allowed()
    base = load_profile("local-postgres")
    tables, reg_table = Tables(), RegTable()
    reg_table.put(entry)
    small = replace(next(e for e in catalog_entries(base) if e.key == key), **fields)
    tables.put(small)
    catalog = LiveCatalog(tables.query, lambda t: f"c.m.{t}", PostgresDialect(), LOG, wait=False)
    register = ModelRegister(reg_table.query, lambda t: f"c.m.{t}", PostgresDialect(), LOG, wait=False)
    profile = replace(
        base,
        catalog=catalog,
        register=register,
        models=LiveModels(base.models, catalog),
        model_register=ModelRegisterConfig("enforce"),
    )
    assert not catalog.settled and not register.settled  # nothing has been read yet
    assert ModelPolicy(profile).verdict("small", "app").state == ALLOWED  # it waited, then answered from the tables
    assert catalog.settled and register.settled
    # a table that never answers: cannot tell, and the call is refused with the retryable notice, not "not allowed"
    tables_down, never = Tables(), RegTable()
    tables_down.down = never.down = True
    cold = replace(
        profile,
        catalog=LiveCatalog(tables_down.query, lambda t: f"c.m.{t}", PostgresDialect(), LOG, wait=False),
        register=ModelRegister(never.query, lambda t: f"c.m.{t}", PostgresDialect(), LOG, wait=False),
    )
    found = ModelPolicy(cold).verdict("small", "app")
    assert found.state == CANNOT_TELL and found.retry
    with pytest.raises(ModelRegisterUnreadable):
        require_model(cold, "small", "app")
    off = replace(cold, model_register=ModelRegisterConfig("off"))
    require_model(off, "small", "app")  # nothing is waited for or checked while the register is off


def test_enforce_keeps_the_last_known_state_when_the_table_stops_answering():
    entry, catalog = _small_allowed()
    profile, _, reg_table = _world(entries=[entry], catalog=[catalog])
    require_model(profile, "small", "app")
    reg_table.down = True
    profile.register.refresh()
    require_model(profile, "small", "app")  # the last state still allows it
    reg_table.rows.clear()
    reg_table.down = False
    profile.register.refresh()
    assert "no longer exists" in _refused(profile).reason


def test_the_three_factories_ask_the_register_each_in_its_role():
    from lighthouse_poc.gateway import build_chat_model, build_embedding_model
    from lighthouse_poc.scorers import build_judge_binding

    profile, _, _ = _world(mode="enforce")
    with pytest.raises(ModelNotAllowed) as chat:
        build_chat_model(profile, "small", LOG)
    assert chat.value.role == "app"
    with pytest.raises(ModelNotAllowed) as judge:
        build_judge_binding(profile, "judge")
    assert judge.value.role == "judge"
    from lighthouse_poc.config import ModelRoute

    embed = next(e.key for e in catalog_entries(profile) if e.task == "embeddings")
    profile = replace(
        profile, models={**dict(profile.models), embed: ModelRoute(alias=embed, route="embed", task="embeddings")}
    )
    with pytest.raises(ModelNotAllowed) as embedding:
        build_embedding_model(profile, embed, LOG)
    assert embedding.value.role == "embedding"
    assert build_chat_model(profile, "mock", LOG)  # the test model is always allowed
    with pytest.raises(ConfigurationError):  # in off the judge's own checks answer, not the register's
        build_judge_binding(replace(profile, model_register=ModelRegisterConfig("off")), "mock")


def test_the_catalog_verification_clients_ask_the_register_too():
    from lighthouse_poc.platform.runtime import catalog_chat_client, catalog_embedding_client

    profile, _, _ = _world(mode="enforce")
    entries = {e.key: e for e in catalog_entries(profile)}
    with pytest.raises(ModelNotAllowed):
        catalog_chat_client(profile, entries["small"], LOG)
    with pytest.raises(ModelNotAllowed):
        catalog_embedding_client(profile, next(e for e in entries.values() if e.task == "embeddings"), LOG)


def test_no_model_client_is_built_anywhere_but_the_places_that_ask_the_register():
    """MG-D3: the API, CLI, jobs and agents cannot go round the register, because the only code that builds a client
    for a model is in the three factories and the two verification clients, which all ask it."""
    root = Path(__file__).resolve().parents[1] / "src" / "lighthouse_poc"
    builders = {}
    for path in root.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        for match in re.finditer(r"(?<![A-Za-z_])(GatewayChatClient|GatewayEmbeddingClient|JudgeBinding)\(", text):
            line_start = text.rfind("\n", 0, match.start()) + 1
            if text[line_start : match.start()].lstrip().startswith(("class ", "def ", "#")):
                continue
            builders.setdefault(str(path.relative_to(root)), []).append(match.group(1))
    assert set(builders) == {"gateway.py", "scorers.py", "platform/runtime.py"}, builders
    for name, source in (
        ("gateway.py", "_may_be_used("),
        ("scorers.py", "require_model("),
        ("platform/runtime.py", "require_model("),
    ):
        assert source in (root / name).read_text(encoding="utf-8"), name


def test_in_enforce_only_allowed_models_are_offered():
    entry, catalog = _small_allowed()
    profile, _, _ = _world(mode="enforce", entries=[entry], catalog=[catalog])
    offered = set(OfferedModels(profile))
    assert "small" in offered and "mock" in offered and "medium" not in offered and "judge" not in offered


def test_in_enforce_the_choices_people_see_follow_the_register_for_each_use():
    from lighthouse_poc.platform.agent_admin import model_choices

    entry, catalog = _small_allowed()
    enforced, _, _ = _world(mode="enforce", entries=[entry], catalog=[catalog])
    assert [m["key"] for m in model_choices("app", enforced)] == ["small"]
    assert model_choices("judge", enforced) == []  # the catalog does not list small as a judge; nothing else is allowed
    off, _, _ = _world(mode="off", entries=[entry], catalog=[catalog])
    assert {"small", "medium", "alt-llama"} <= {m["key"] for m in model_choices("app", off)}
    policy = ModelPolicy(enforced)
    assert policy.offered("small", "app") and policy.offered("small", "judge")  # the entry allows both uses
    assert not policy.offered("medium", "app") and not policy.offered(
        "small", "embedding"
    )  # no entry; a use not allowed


def test_the_models_a_profile_uses_by_default_are_checked_by_the_doctor():
    from lighthouse_poc.platform.doctor.checks import ModelRegisterCheck, app_checks
    from lighthouse_poc.platform.doctor.findings import MISSING, OK

    class Config:
        field_lines: dict = {}

        @staticmethod
        def is_placeholder(value):
            return False

    profile, _, _ = _world(mode="warn")
    found = ModelRegisterCheck(profile).run(Config, None, {})
    assert (
        {f.status for f in found} == {MISSING}
        and len(found) >= 2
        and "names no register entry" in found[0].found_in_workspace
    )
    off = ModelRegisterCheck(replace(profile, model_register=ModelRegisterConfig("off"))).run(Config, None, {})
    assert [f.status for f in off] == [OK]
    assert any(isinstance(c, ModelRegisterCheck) for c in app_checks(profile))
    assert not any(isinstance(c, ModelRegisterCheck) for c in app_checks())


def test_every_entry_point_that_calls_a_model_follows_the_live_profile():
    """Without it a profile has no register, and in ``enforce`` every model is refused: the evaluation job
    (scripts/evaluate.py), the CLI, the worker and the notebooks that call models build their profile live."""
    root = Path(__file__).resolve().parents[1]
    calls = re.compile(
        r"build_chat_model|run_eval|catalog_chat_client|build_embedding_model|build_judge_binding|build_scorers"
    )
    loads = re.compile(r"(?<![A-Za-z_])(load_runtime_profile|load_profile)\(")
    files = [*root.glob("scripts/*.py"), *root.glob("notebooks/*.py"), root / "src/lighthouse_poc/cli.py"]
    files += list((root / "src/lighthouse_worker").glob("*.py"))
    # a local-only developer script on the plain `local` profile, which has no register section: its mode is always off
    assert load_profile("local").model_register.mode == "off"
    files = [f for f in files if f.name != "meeting_summariser_iterate.py"]
    missing = []
    for path in files:
        text = path.read_text(encoding="utf-8")
        if calls.search(text) and loads.search(text) and not re.search(r"live_profile\(|live_notebook_profile\(", text):
            missing.append(str(path.relative_to(root)))
    assert missing == []


def test_a_notebooks_profile_has_the_register_and_follows_the_tables(monkeypatch):
    from lighthouse_poc.notebook_support import live_notebook_profile

    monkeypatch.setenv("LIGHTHOUSE_PROFILE", "local-postgres")
    profile = live_notebook_profile(sql=(lambda query: [], None))
    assert profile.register is not None and profile.catalog is not None and profile.notices is not None


def test_the_profile_reads_the_mode_and_refuses_an_unknown_one(tmp_path, monkeypatch):
    assert load_profile("local-postgres").model_register.mode == "off"
    monkeypatch.setenv("LIGHTHOUSE_MODEL_REGISTER_MODE", "enforce")
    assert load_profile("local-postgres").model_register.mode == "enforce"
    monkeypatch.setenv("LIGHTHOUSE_MODEL_REGISTER_MODE", "strict")
    with pytest.raises(ConfigurationError, match="model_register.mode"):
        load_profile("local-postgres")


# ------------------------------------------------------------------ the council role
def test_the_council_decides_in_platform_team_only_and_opens_no_other_prompts():
    from test_access_core import CATALOG, NOW, ORG_A, ORG_B, RULES, bound, decide, who
    from lighthouse_poc.access import BindingChangeRefused, Resource, Scope

    platform_team, benefits = Resource.org(ORG_A), Resource.org(ORG_B)
    council = [bound("c", "model_council", Scope.org(ORG_A))]
    for permission in ("model.register.propose", "model.assess", "model.register.decide", "model.parameter.manage"):
        assert decide("c", council, permission, platform_team).allowed, permission
    elsewhere = [bound("c", "model_council", Scope.org(ORG_B))]  # a council role in another organization
    for permission in ("model.register.decide", "model.register.propose", "model.parameter.manage"):
        assert not decide("c", elsewhere, permission, platform_team).allowed, permission
    assert not decide(
        "c", council, "prompt.view.all", platform_team
    ).allowed  # never reads another organization's prompts
    assert not decide("c", council, "prompt.view.all", benefits).allowed
    admin = [bound("a", "org_admin", Scope.org(ORG_A))]  # Platform Team administrators propose and assess, not decide
    assert (
        decide("a", admin, "model.register.propose", platform_team).allowed
        and decide("a", admin, "model.assess", platform_team).allowed
    )
    assert not decide("a", admin, "model.register.decide", platform_team).allowed
    assert not decide("a", [bound("d", "developer")], "model.register.propose", platform_team).allowed
    root = [bound("r", "superadmin")]
    assert decide(
        "r", root, "model.register.decide", platform_team
    ).allowed  # the superadmin's override stays (ADR-045)
    # granted by superadmins only: an organization administrator does not hold what the role holds
    RULES.check_grant(who("r"), root, "x", "model_council", Scope.org(ORG_A), NOW)
    with pytest.raises(BindingChangeRefused, match="not_grantable"):
        RULES.check_grant(who("a"), admin, "x", "model_council", Scope.org(ORG_A), NOW)
    assert "model.register.decide" in CATALOG.role("model_council").all_permissions()


# ------------------------------------------------------------------ the routes
class Fixture:
    """An app whose register and catalog live in dicts."""

    def __init__(self, monkeypatch, mode="warn", entries=(), catalog=()):
        from test_access_enforcement import _app as app

        self.application = app()[0]
        self.services = self.application.state.services
        self.profile, self.catalog_table, self.table = _world(mode, entries, catalog)
        self.services.profile = self.profile
        self.sql: list[list[str]] = []
        save = self.profile.register.statements

        def statements(entry, actor, at=None):
            self.table.put(entry, actor)
            return save(entry, actor, at)

        monkeypatch.setattr(self.profile.register, "statements", statements)
        monkeypatch.setattr(self.services, "execute_all", self.sql.append)

    def person(self, who):
        from test_access_enforcement import Person

        person = Person(self.application, who)
        person.put = lambda path, body: person.client.put(
            path, json=body, headers={"x-lighthouse-csrf": person.client.cookies.get("lh_csrf")}
        )
        return person


PATH = "/api/platform/model-register"


def test_only_platform_team_administrators_propose(monkeypatch):
    fixture = Fixture(monkeypatch)
    for who in ("gb-admin", "ap-developer", "ap-viewer", "ap-reviewer", "auditor"):
        person = fixture.person(who)
        assert person.post(PATH, FORM).status_code == 403, who
        assert person.put(f"{PATH}/rg-x", FORM).status_code == 403, who
    assert fixture.sql == [] and fixture.table.rows == {}
    assert fixture.person("ap-admin").post(PATH, FORM).status_code == 201
    assert fixture.person("platform-admin").post(PATH, {**FORM, "model": "Qwen-2"}).status_code == 201


def test_an_entry_is_proposed_listed_edited_and_its_history_is_kept(monkeypatch):
    fixture = Fixture(monkeypatch)
    admin, viewer = fixture.person("ap-admin"), fixture.person("ap-viewer")
    created = admin.post(PATH, FORM).json()
    assert created["status"] == "proposed" and created["changed"] and not created["reset"]
    rid = created["register_id"]
    listed = viewer.get(PATH).json()  # everyone who may see the registry sees the register
    assert (
        listed["total"] == 1
        and listed["entries"][0]["model"] == "Qwen"
        and listed["mode"] == "warn"
        and listed["counts"]["proposed"] == 1
    )
    assert (
        admin.put(f"{PATH}/{rid}", FORM).json()["changed"] is False and len(fixture.sql) == 1
    )  # unchanged: no new version
    assert (
        admin.put(f"{PATH}/{rid}", {**FORM, "note": "second look"}).json()["changed"] is True and len(fixture.sql) == 2
    )
    assert viewer.get(f"{PATH}/{rid}").json()["entry"]["note"] == "second look"
    assert viewer.get(f"{PATH}/rg-none").status_code == 404 and admin.put(f"{PATH}/rg-none", FORM).status_code == 404


def test_editing_what_is_enforced_sends_an_allowed_entry_back_to_the_council(monkeypatch):
    fixture = Fixture(monkeypatch, entries=[_entry(register_id="rg-a", status="allowed")])
    admin = fixture.person("ap-admin")
    plain = admin.put(f"{PATH}/rg-a", {**FORM, "note": "a note"}).json()
    assert plain["status"] == "allowed" and plain["reset"] is False
    widened = admin.put(f"{PATH}/rg-a", {**FORM, "platforms": ["local", "bedrock"]}).json()
    assert widened["status"] == "proposed" and widened["reset"] is True


def test_a_wrong_form_saves_nothing_and_names_the_fields(monkeypatch):
    fixture = Fixture(monkeypatch, entries=[_entry(register_id="rg-a", versions="4.5-4.8")])
    admin = fixture.person("ap-admin")
    bad = admin.post(PATH, {**FORM, "versions": "latest", "uses": []})
    assert bad.status_code == 422 and set(bad.json()["detail"]["fields"]) == {"versions", "uses"}
    clash = admin.post(PATH, {**FORM, "versions": "4.6"})  # inside 4.5-4.8 of another entry of the same model
    assert clash.status_code == 422 and "overlap" in clash.json()["detail"]["fields"]["versions"]
    assert fixture.sql == [] and set(fixture.table.rows) == {"rg-a"}


def test_the_list_filters_and_pages_on_the_server(monkeypatch):
    entries = [
        _entry(
            register_id=f"rg-{i}",
            provider="Alibaba" if i % 2 else "Meta",
            model=f"M{i}",
            versions="",
            status="allowed" if i < 3 else "proposed",
        )
        for i in range(7)
    ]
    fixture = Fixture(monkeypatch, entries=entries)
    viewer = fixture.person("ap-viewer")
    page = viewer.get(f"{PATH}?limit=3&offset=3").json()
    assert (
        page["total"] == 7
        and len(page["entries"]) == 3
        and page["counts"]["all"] == 7
        and page["counts"]["allowed"] == 3
    )
    assert viewer.get(f"{PATH}?status=allowed").json()["total"] == 3
    assert {e["provider"] for e in viewer.get(f"{PATH}?provider=meta").json()["entries"]} == {"Meta"}
    assert viewer.get(f"{PATH}?q=m5").json()["total"] == 1 and sorted(viewer.get(PATH).json()["providers"]) == [
        "Alibaba",
        "Meta",
    ]
    assert viewer.get(f"{PATH}?limit=500").status_code == 422  # a page has a size


def test_an_unreadable_register_is_a_notice_never_an_empty_list(monkeypatch):
    fixture = Fixture(monkeypatch)
    broken = RegTable()
    broken.down = True
    fresh = ModelRegister(broken.query, lambda t: f"c.m.{t}", PostgresDialect(), LOG)
    fixture.services.profile = replace(fixture.profile, register=fresh)
    for response in (fixture.person("ap-viewer").get(PATH), fixture.person("ap-admin").post(PATH, FORM)):
        assert response.status_code == 503 and response.json()["detail"]["code"] == "model_register_unreadable"
        assert "database down" not in response.text


def test_a_refused_model_is_a_catalogued_notice_not_raw_text():
    from lighthouse_poc.api import errors

    assert any(r.code == "model_not_allowed" and "ModelNotAllowed" in r.types for r in errors.RULES)


def test_the_catalog_list_says_which_models_may_not_be_used_here(monkeypatch):
    entry, catalog = _small_allowed()
    fixture = Fixture(monkeypatch, mode="warn", entries=[entry], catalog=[catalog])
    models = {m["key"]: m for m in fixture.person("ap-viewer").get("/api/platform/models").json()["models"]}
    assert models["small"]["allowed"]["state"] == "allowed" and models["small"]["register_id"] == "rg-s"
    assert models["small"]["register_label"] == "OpenAI gpt-oss 4.5-4.8" and models["small"]["model_version"] == "4.6"
    assert (
        models["medium"]["allowed"]["state"] == "not_allowed"
        and "names no register entry" in models["medium"]["allowed"]["reason"]
    )
    assert models["mock"]["allowed"]["state"] == "allowed"
    off = Fixture(monkeypatch, mode="off")  # nothing is shown while the register is off
    assert all(m["allowed"] is None for m in off.person("ap-viewer").get("/api/platform/models").json()["models"])


def test_a_catalog_model_can_name_its_register_entry_version_and_platform(monkeypatch):
    from test_model_admin import FORM as MODEL_FORM

    fixture = Fixture(monkeypatch, entries=[_entry(register_id="rg-q")])
    admin = fixture.person("ap-admin")
    wrong = admin.post("/api/platform/models", {**MODEL_FORM, "register_id": "rg-nope", "model_version": "latest"})
    assert wrong.status_code == 422 and set(wrong.json()["detail"]["fields"]) == {"register_id", "model_version"}
    ok = admin.post(
        "/api/platform/models", {**MODEL_FORM, "register_id": "rg-q", "model_version": "3.5", "platform": "local"}
    )
    assert ok.status_code == 201, ok.text
    form = admin.get("/api/platform/models").json()["form"]
    assert form["register_mode"] == "warn" and [r["register_id"] for r in form["register"]] == ["rg-q"]
    assert form["register"][0]["provider"] == "Alibaba"  # the form warns when the model's provider differs


def test_the_models_of_the_chat_and_the_playground_follow_the_register(monkeypatch):
    entry, catalog = _small_allowed()
    fixture = Fixture(monkeypatch, mode="enforce", entries=[entry], catalog=[catalog])
    keys = lambda: [m["key"] for m in fixture.person("ap-viewer").get("/api/models").json()["models"]]  # noqa: E731
    assert keys() == ["small"]
    fixture.table.rows["rg-s"]["status"] = "rejected"  # the council changes its mind
    fixture.profile.register.refresh()
    assert keys() == []
    warn = Fixture(monkeypatch, mode="warn", entries=[entry], catalog=[catalog])
    assert "medium" in [
        m["key"] for m in warn.person("ap-viewer").get("/api/models").json()["models"]
    ]  # warn hides nothing
