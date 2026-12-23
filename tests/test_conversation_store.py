"""PF7: where conversations are kept is reported, never a silent fallback, and Lakebase is found without PGHOST."""

from __future__ import annotations

import logging

import pytest

from lighthouse_poc.exceptions import ConfigurationError
from lighthouse_poc.platform.doctor.checks import ConversationStoreCheck, app_checks, default_checks
from lighthouse_poc.platform.doctor.findings import MISSING, OK, UNKNOWN
from lighthouse_poc.sessions.factory import make_store
from lighthouse_poc.sessions.postgres import Connector, lakebase_target
from lighthouse_poc.sessions.status import store_report

LOG = logging.getLogger("test")


def _never(project, branch):  # pragma: no cover - fails the test if reached
    raise AssertionError("the workspace was asked although a host was given")


def _reached(env):
    return "databricks_postgres", None


def test_a_bound_database_resource_wins():
    target = lakebase_target({"PGHOST": "bound", "PGDATABASE": "db", "LIGHTHOUSE_LAKEBASE_HOST": "other"}, _never)
    assert (target.host, target.database, target.host_from) == ("bound", "db", "PGHOST")


def test_a_host_setting_is_used_without_asking_the_workspace():
    target = lakebase_target({"LIGHTHOUSE_LAKEBASE_HOST": "set", "LIGHTHOUSE_LAKEBASE_DATABASE": "app_db"}, _never)
    assert (target.host, target.database, target.host_from) == ("set", "app_db", "LIGHTHOUSE_LAKEBASE_HOST")


def test_an_autoscaling_project_is_found_by_name_when_pghost_is_missing():
    asked = []

    def resolve(project, branch):
        asked.append((project, branch))
        return "endpoint-host"

    target = lakebase_target({"LIGHTHOUSE_LAKEBASE_INSTANCE": "proj"}, resolve)
    assert asked == [("proj", "production")]
    assert (target.host, target.database, target.host_from) == ("endpoint-host", "databricks_postgres", "project proj")
    lakebase_target({"LIGHTHOUSE_LAKEBASE_INSTANCE": "proj", "LIGHTHOUSE_LAKEBASE_BRANCH": "dev"}, resolve)
    assert asked[-1] == ("proj", "dev")


def test_no_host_and_no_project_names_every_way_to_fix_it():
    with pytest.raises(ConfigurationError) as raised:
        lakebase_target({}, _never)
    for way in ("PGHOST", "LIGHTHOUSE_LAKEBASE_HOST", "LIGHTHOUSE_LAKEBASE_INSTANCE"):
        assert way in str(raised.value)


def test_the_connector_uses_the_found_host(monkeypatch):
    monkeypatch.setattr("lighthouse_poc.sessions.postgres._endpoint_host", lambda project, branch: "found-host")
    connector = Connector.from_env("lakebase", {"LIGHTHOUSE_LAKEBASE_INSTANCE": "proj", "DATABRICKS_CLIENT_ID": "sp"})
    assert connector.describe() == "lakebase:found-host/databricks_postgres"


def test_a_fallback_is_reported_with_its_reason(tmp_path):
    store, _, effective = make_store("lakebase", str(tmp_path / "s.db"), LOG)  # no host, no project here
    report = store_report(effective)
    assert report["requested"] == "lakebase" and report["in_use"] == "sqlite"
    assert report["fallback"] is True and report["survives_restart"] is False
    assert "LIGHTHOUSE_LAKEBASE_INSTANCE" in report["reason"]  # our own message, not only a type name


def test_reports_without_a_fallback():
    assert store_report("lakebase") == {
        "requested": "lakebase",
        "in_use": "lakebase",
        "fallback": False,
        "survives_restart": True,
    }
    assert store_report("sqlite")["survives_restart"] is False and store_report("sqlite")["fallback"] is False


class _Config:
    field_lines = {"lakebase_project": 7}


def _finding(env, resolve=_never):
    [found] = ConversationStoreCheck(env, resolve, diagnose=_reached).run(_Config(), None, {})
    return found


def test_the_doctor_says_where_conversations_are_kept():
    assert _finding({"LIGHTHOUSE_SESSION_STORE": "lakebase", "PGHOST": "h"}).status == OK
    ok = _finding({"LIGHTHOUSE_SESSION_STORE": "lakebase", "LIGHTHOUSE_LAKEBASE_INSTANCE": "p"}, lambda p, b: "h")
    assert ok.status == OK and "project p" in ok.found_in_workspace
    assert "conversation_store" in ok.found_in_workspace  # found is not connected: health says that (self-review)
    missing = _finding({"LIGHTHOUSE_SESSION_STORE": "lakebase"})
    assert missing.status == MISSING and "SQLite" in missing.found_in_workspace and missing.ask
    sqlite = _finding({})
    assert sqlite.status == UNKNOWN and "lost when the app restarts" in sqlite.found_in_workspace


def test_the_store_check_runs_only_inside_the_app():
    # a notebook or a terminal has no app settings: the check would always warn there
    assert not any(isinstance(c, ConversationStoreCheck) for c in default_checks())
    assert any(isinstance(c, ConversationStoreCheck) for c in app_checks())
