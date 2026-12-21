"""Agent Registry (ADR-026): registry entries, the default entry, conversations per agent,
and the chat refusing an agent that cannot run here."""

import json
import logging

import pytest

from lighthouse_poc.platform.agent_registry import DEFAULT_AGENT, AgentRegistry, entries_from_rows, seed_rows
from lighthouse_poc.platform.queries import PlatformQueries
from lighthouse_poc.sessions.store import SqliteSessionStore

from test_api import _client, _events

LOG = logging.getLogger("test")
QUERIES = PlatformQueries(obs="c.obs", mkt="c.mkt")


def _rows_with(extra_agent: dict | None = None):
    rows = seed_rows()
    agents = [dict(rows["agent"][0])]
    if extra_agent:
        agents.append(extra_agent)
    return agents, rows["agent_version"], rows["agent_tool"]


def test_seed_rows_rebuild_the_default_entry():
    entries = entries_from_rows(*_rows_with())
    assert entries == [DEFAULT_AGENT]
    copilot = entries[0]
    assert copilot.runnable and copilot.version.model_key is None and copilot.version.judge_model_key == "judge"
    assert [t.tool_name for t in copilot.tools] == [
        "get_claim_case",
        "search_guidance",
        "ask_portfolio",
        "draft_handoff",
    ]


def test_default_agent_comes_first_and_unknown_runtimes_are_listed_not_runnable():
    other = {
        "agent_id": "a_intake",
        "display_name": "Aardvark intake",
        "agent_type": "workflow",
        "status": "live",
        "current_version": None,
        "is_default": False,
        "runtime": "elsewhere.intake",
        "interface": "chat",
    }
    entries = entries_from_rows(*_rows_with(other))
    assert [e.agent_id for e in entries] == ["claims_copilot", "a_intake"]
    assert entries[1].version is None and entries[1].tools == () and not entries[1].runnable


def test_registry_reads_named_queries_and_falls_back_to_the_default():
    agents, versions, tools = _rows_with()
    answers = {
        "FROM c.mkt.agent WHERE is_current = TRUE ORDER BY": agents,
        "FROM c.mkt.agent_version v": versions,
        "FROM c.mkt.agent_tool t": tools,
    }
    registry = AgentRegistry(lambda sql: next(v for k, v in answers.items() if k in sql), QUERIES, LOG)
    entries, status = registry.entries()
    assert status == {"source": "registry", "detail": None} and entries[0].agent_id == "claims_copilot"

    def broken(sql):
        raise RuntimeError("TABLE_OR_VIEW_NOT_FOUND")

    entries, status = AgentRegistry(broken, QUERIES, LOG).entries()
    assert entries == [DEFAULT_AGENT] and status["source"] == "built-in" and "RuntimeError" in status["detail"]
    entries, status = AgentRegistry(lambda sql: [{"unexpected": 1}], QUERIES, LOG).entries()
    assert entries == [DEFAULT_AGENT] and "KeyError" in status["detail"]  # malformed rows: same fallback
    entries, status = AgentRegistry(lambda sql: [], QUERIES, LOG).entries()
    assert entries == [DEFAULT_AGENT] and "empty" in status["detail"]


def test_named_queries_read_the_current_version_only():
    assert "FROM c.mkt.agent WHERE is_current = TRUE" in QUERIES.agents()  # SCD2 (revision 0019)
    assert "a.current_version = v.version" in QUERIES.agent_versions()
    assert (
        "a.current_version = t.version" in QUERIES.agent_tools()
        and "ORDER BY t.agent_id, t.position" in QUERIES.agent_tools()
    )


def test_sqlite_conversations_belong_to_an_agent_and_old_stores_are_upgraded(tmp_path):
    import sqlite3

    path = tmp_path / "s.db"
    with sqlite3.connect(path) as c:  # a store created before the registry
        c.executescript(
            "CREATE TABLE chat_session (session_id TEXT PRIMARY KEY, title TEXT NOT NULL, model TEXT, "
            "created_at TEXT NOT NULL, updated_at TEXT NOT NULL);"
            "INSERT INTO chat_session VALUES ('old', 'Earlier chat', NULL, 't', 't');"
        )
    store = SqliteSessionStore(path)
    assert store.get("old").agent_id == "claims_copilot"
    store.create("Intake question", agent_id="intake_helper")
    assert [s.session_id for s in store.list(agent_id="claims_copilot")] == ["old"]
    assert [s.title for s in store.list(agent_id="intake_helper")] == ["Intake question"]
    assert len(store.list()) == 2


@pytest.fixture(autouse=True)
def _no_usage_recording(monkeypatch):
    monkeypatch.setenv("LIGHTHOUSE_RECORD_USAGE", "false")


def test_agents_endpoint_reports_the_registry_source():
    from test_api_registry import _client as registry_client

    client = registry_client()[0]
    body = client.get("/api/agents").json()
    agent = body["agents"][0]
    assert body["registry"]["source"] == "built-in"  # the fake warehouse has no registry rows
    assert agent["id"] == "claims_copilot" and agent["is_default"] and agent["runnable"]
    assert agent["model_source"] == "app setting" and agent["judge_model"] == "judge"
    assert agent["prompt_name"].endswith(".claim_settlement_review")


def test_chat_and_sessions_per_agent():
    client, _, _ = _client()
    first = _events(client.post("/api/chat", json={"message": "Prepare A", "agent_id": "claims_copilot"}))
    session_id = first[0]["session_id"]
    assert client.get(f"/api/sessions/{session_id}").json()["agent_id"] == "claims_copilot"
    assert [s["session_id"] for s in client.get("/api/sessions?agent=claims_copilot").json()["sessions"]] == [
        session_id
    ]
    assert client.get("/api/sessions?agent=someone_else").json()["sessions"] == []
    assert client.get("/api/sessions?agent=Bad-Id").status_code == 422


def test_chat_refuses_an_agent_that_cannot_run_here_with_a_catalogued_notice():
    client, copilot, _ = _client()
    events = _events(client.post("/api/chat", json={"message": "hi", "agent_id": "unknown_agent"}))
    assert [e["type"] for e in events] == ["error"] and events[0]["code"] == "agent_unavailable"
    assert "not registered" not in json.dumps(events[0])  # raw text never reaches the user
    assert events[0]["title"] == "This agent cannot be opened here" and copilot.calls == []
