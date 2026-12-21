"""config/lifecycle.yaml (ADR-037, ADR-038): retire rules, list filters and prompt releases are configuration."""

import logging

import pytest

from lighthouse_poc.exceptions import ConfigurationError
from lighthouse_poc.lifecycle import Lifecycle, load_lifecycle, parse
from lighthouse_poc.platform.agent_admin import AgentChangeRefused, refuse_retire
from lighthouse_poc.platform.agent_registry import DEFAULT_AGENT
from lighthouse_poc.platform.dialect import PostgresDialect
from lighthouse_poc.platform.prompt_release import PromptReleases, PromptReleaseWriter, Release

LOG = logging.getLogger("test")


def test_the_shipped_file_matches_the_defaults_the_code_falls_back_to():
    assert load_lifecycle() == Lifecycle()
    life = load_lifecycle()
    assert "use_case_studio" in life.protected_use_cases and life.checks("prompt", "live_agent")
    assert life.filters["prompts"].as_dict() == {"options": ["all", "published", "retired"], "default": "all"}


@pytest.mark.parametrize(
    "data, message",
    [
        ({"retire": {"refuse_while": {"prompt": ["live_agent", "moon_phase"]}}}, "knows only"),
        ({"filters": {"agents": {"options": ["all", "gone"], "default": "all"}}}, "needs options"),
        ({"filters": {"agents": {"options": ["all", "live"], "default": "retired"}}}, "needs options"),
        ({"filters": {"models": {"options": ["all"]}}}, "not a list page"),
        ({"releases": {"slots": {"current": "now", "previous": "now"}}}, "must differ"),
        ({"retire": {"protected": {"use_cases": "use_case_studio"}}}, "list of names"),
    ],
)
def test_wrong_values_are_refused_with_the_field_named(data, message):
    with pytest.raises(ConfigurationError, match=message):
        parse(data)


def test_choices_change_what_the_code_does():
    life = parse(
        {
            "retire": {"protected": {"default_agent": False}, "refuse_while": {"prompt": []}},
            "filters": {"agents": {"options": ["live", "all"], "default": "live"}},
            "releases": {"keep_previous": False, "slots": {"current": "now", "previous": "before"}},
        }
    )
    assert not life.checks("prompt", "live_agent") and life.filters["agents"].default == "live"
    refuse_retire(DEFAULT_AGENT, protect_default=life.protect_default_agent)  # allowed by configuration
    with pytest.raises(AgentChangeRefused):
        refuse_retire(DEFAULT_AGENT)
    writer = PromptReleaseWriter("t", PostgresDialect(), lifecycle=life)
    from datetime import datetime, timezone

    sql = writer.release(Release("a", "p", "2", "x", None, None, datetime.now(timezone.utc)), "me")
    assert len(sql) == 2 and "'now'" in sql[0] and "'before'" not in " ".join(sql)  # no previous slot kept


def test_releases_can_be_switched_off(monkeypatch):
    import lighthouse_poc.lifecycle as lifecycle

    monkeypatch.setattr(lifecycle, "load_lifecycle", lambda path=None: parse({"releases": {"enabled": False}}))
    written = []
    releases = PromptReleases(
        lambda: PromptReleaseWriter("t", PostgresDialect()),
        written.append,
        lambda: [DEFAULT_AGENT],
        lambda s: s,
        lambda n: [],
        LOG,
    )
    assert releases.agent_retired("claims_copilot", "p") == "skipped" and written == []


def test_the_pages_get_their_filters_from_the_configuration():
    from tests.test_api_registry import _client

    client, _, _, _ = _client()
    assert client.get("/api/prompts").json()["filters"] == {
        "options": ["all", "published", "retired"],
        "default": "all",
    }


def test_status_labels_colours_and_the_status_column_are_configuration():
    life = parse(
        {"statuses": {"active": {"label": "In use", "tone": "accent"}}, "columns": {"use_cases": {"status": False}}}
    )
    assert (
        life.statuses["active"] == {"label": "In use", "tone": "accent"} and life.statuses["retired"]["tone"] == "bad"
    )
    assert life.display()["columns"] == {"use_cases": {"status": False}}
    with pytest.raises(ConfigurationError, match="tone must be one of"):
        parse({"statuses": {"active": {"tone": "#00ff00"}}})  # brand tokens only, never a colour value
    with pytest.raises(ConfigurationError, match="is not a status"):
        parse({"statuses": {"archived": {"label": "x"}}})
    shipped = load_lifecycle()
    assert (
        shipped.statuses["active"]["tone"] == "ok" and shipped.statuses["live"]["tone"] == "ok"
    )  # green, as agents show it
