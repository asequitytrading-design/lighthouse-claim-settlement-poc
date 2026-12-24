"""Q11: agent chat turns as background jobs (docs/spec-async-jobs.md). The page streams a turn while it is open; if the
person leaves, the turn finishes and the conversation shows it; Stop cancels it; the job store keeps no text."""

from __future__ import annotations

import json
import threading
import time

import pytest
from test_api import _client, _events

from lighthouse_poc import chat_jobs
from lighthouse_poc.agents.core.agent import AgentEvent
from lighthouse_poc.exceptions import ModelInvocationError


class _Slow:
    """An agent that waits between its tool call and its answer until the test lets it go on."""

    def __init__(self):
        self.go, self.started, self.calls = threading.Event(), threading.Event(), 0

    def run(self, message, history=None, model_key=None):
        self.calls += 1
        yield AgentEvent("tool_call", {"id": "c0", "name": "get_claim_case", "arguments": {}})
        self.started.set()
        self.go.wait(10)
        yield AgentEvent("answer", {"text": f"answer to {message}", "citations": []})
        yield AgentEvent("done", {})


def _with(agent):
    client, _, _ = _client()
    client.services.chats._copilot_factory = lambda: agent
    client.services.chats._copilot = None
    return client


def _turn(client, message="Prepare A"):
    """Start a turn without following it, as when the person leaves at once: (conversation, turn)."""
    services = client.services
    session = services.store.create("t", None, agent_id="claims_copilot")
    from lighthouse_poc.sessions.store import Message, _now

    services.store.append(session.session_id, Message("user", message, _now()))
    return session.session_id, services.chats.start_turn(session, "claims_copilot", message, None, 0, (None, None))


def _ended(client, turn_id, seconds=10):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        turn = client.services.store.turn(turn_id)
        if turn is not None and not turn.open:
            return turn
        time.sleep(0.03)
    raise AssertionError("the turn did not end")


def test_a_turn_is_a_job_and_the_stream_names_it():
    client, copilot, _ = _client()
    events = _events(client.post("/api/chat", json={"message": "Prepare A"}))
    assert [e["type"] for e in events][:2] == ["session", "turn"] and events[-1]["type"] == "done"
    job = client.services.chats._job_state(events[1]["job_id"])
    assert chat_jobs.is_turn(job.kind) and job.result == {"answered": True, "tools": 1}  # counts, never text
    assert "answer to" not in json.dumps(client.get("/api/jobs").json())


def test_a_turn_finishes_when_the_person_leaves_and_shows_on_return():
    agent = _Slow()
    client = _with(agent)
    session_id, turn_id = _turn(client)
    assert agent.started.wait(5)
    opened = client.get(f"/api/sessions/{session_id}").json()
    assert opened["turn"]["turn_id"] == turn_id and opened["turn"]["status"] == "running"
    agent.go.set()
    assert _ended(client, turn_id).status == "done"
    back = client.get(f"/api/sessions/{session_id}").json()
    assert back["turn"] is None and back["messages"][-1]["content"] == "answer to Prepare A"
    rest = _events(client.get(f"/api/sessions/{session_id}/turns/{turn_id}?after=1"))  # the page catches up
    assert [e["type"] for e in rest] == ["answer", "done"]


def test_stop_cancels_the_turn_and_saves_no_answer():
    agent = _Slow()
    client = _with(agent)
    session_id, turn_id = _turn(client)
    assert agent.started.wait(5)
    assert client.post(f"/api/jobs/{turn_id}/cancel").status_code == 200
    time.sleep(0.3)  # the model call already sent takes its time; the worker sees the cancel meanwhile (every 0.05 s)
    agent.go.set()  # that call is waited for, then nothing more runs
    turn = _ended(client, turn_id)
    assert turn.status == "stopped" and turn.events[-1]["type"] == "stopped"
    assert [m["role"] for m in client.get(f"/api/sessions/{session_id}").json()["messages"]] == ["user"]


def test_two_turns_run_at_the_same_time():
    agent = _Slow()
    client = _with(agent)
    first = _turn(client, "one")[1]
    end = time.monotonic() + 5
    while agent.calls < 1 and time.monotonic() < end:
        time.sleep(0.02)
    second = _turn(client, "two")[1]
    while agent.calls < 2 and time.monotonic() < end:
        time.sleep(0.02)
    assert agent.calls == 2  # the second started while the first still waited: no process-wide lock
    agent.go.set()
    assert _ended(client, first).status == "done" and _ended(client, second).status == "done"


def test_an_agent_failure_shows_its_catalogued_notice():
    class Failing:
        def run(self, message, history=None, model_key=None):
            yield AgentEvent("tool_call", {"id": "c0", "name": "x", "arguments": {}})
            raise ModelInvocationError("endpoint down: secret detail", "unavailable")

    client = _with(Failing())
    events = _events(client.post("/api/chat", json={"message": "Prepare A"}))
    error = events[-1]
    assert error["type"] == "error" and error["code"] == "model_unavailable"
    assert "secret detail" not in json.dumps(events)  # the worker stores the error's class names, never its text


def test_a_conversation_deleted_before_the_worker_took_the_turn_ends_the_turn():
    agent = _Slow()
    client = _with(agent)
    session_id, turn_id = _turn(client)
    if agent.started.wait(0.01):  # the worker was quicker: nothing to show here
        agent.go.set()
        return
    client.services.store.delete(session_id)
    agent.go.set()
    end = time.monotonic() + 5
    while client.services.chats._job_state(turn_id).status.open and time.monotonic() < end:
        time.sleep(0.03)
    assert not client.services.chats._job_state(turn_id).status.open


def test_another_person_cannot_follow_the_turn():
    from tests.test_access_agents import _agents_app, _chat
    from tests.test_access_enforcement import Person

    app, _, _ = _agents_app()
    developer = Person(app, "ap-developer")
    events = _chat(developer)
    session_id, turn_id = events[0]["session_id"], events[1]["job_id"]
    other = Person(app, "ap-admin")
    assert other.get(f"/api/sessions/{session_id}/turns/{turn_id}").status_code == 404
    assert developer.get(f"/api/sessions/{session_id}/turns/{turn_id}").status_code == 200


def test_an_agent_that_cannot_be_built_ends_the_turn_with_its_own_notice():
    """Live run (Q11): the local stack's agent needs a workspace host. The page showed a generic notice and the
    conversation kept the reply 'waiting' for good; now the turn ends failed with the cause's catalogued notice."""
    from lighthouse_poc.exceptions import ConfigurationError

    client, _, _ = _client()

    def broken():
        raise ConfigurationError("The workspace host is not known: set DATABRICKS_HOST")

    client.services.chats._copilot_factory = broken
    client.services.chats._copilot = None
    events = _events(client.post("/api/chat", json={"message": "Prepare A"}))
    error = events[-1]
    assert error["type"] == "error" and error["code"] not in ("turn_failed", "unexpected")
    assert "DATABRICKS_HOST" not in json.dumps(events)
    session_id, turn_id = events[0]["session_id"], events[1]["job_id"]
    assert client.services.store.turn(turn_id).status == "failed"
    assert client.get(f"/api/sessions/{session_id}").json()["turn"] is None


def test_a_turn_with_conversations_in_a_local_file_runs_only_in_its_own_process():
    """Live run (Q11): another process on the same job queue (the running app) took the turn in 2 ms and could not
    find the conversation in its own SQLite file. Such turns now have this process's own kind; shared stores keep
    ``chat.turn`` for any worker."""
    from dataclasses import replace

    first, _, _ = _client()
    second, _, _ = _client()
    one, two = first.services.chats.turn_kind(), second.services.chats.turn_kind()
    assert one.startswith("chat.turn.local.") and two.startswith("chat.turn.local.") and one != two
    shared = first.services
    shared.settings = replace(shared.settings, session_store="lakebase")
    assert shared.chats.turn_kind() == chat_jobs.CHAT_TURN


def test_turns_left_unfinished_when_the_app_stopped_end_at_its_next_start():
    agent = _Slow()
    client = _with(agent)
    worker = client.services  # the test worker would take the turn: stop it first, as if the process had stopped
    from job_harness import stop_chat_workers

    stop_chat_workers()
    session_id, turn_id = _turn(client)
    assert client.services.store.turn(turn_id).status == "queued"
    worker.chats.prepare_chat_turns()  # what a start does
    assert client.services.store.turn(turn_id).status == "failed"
    job = client.services.chats._job_state(turn_id)
    assert job.status.value == "failed" and job.notice_code == "job_interrupted"
    assert client.get(f"/api/sessions/{session_id}").json()["turn"] is None


def test_stop_while_the_reply_waits_ends_it_stopped_not_failed():
    """Screen check (Q11): Stop pressed before the worker took the reply showed a generic error."""
    from job_harness import stop_chat_workers

    client, _, _ = _client()
    stop_chat_workers()  # nobody takes the turn: it waits
    session_id, turn_id = _turn(client)
    assert client.post(f"/api/jobs/{turn_id}/cancel").status_code == 200
    events = _events(client.get(f"/api/sessions/{session_id}/turns/{turn_id}"))
    assert [e["type"] for e in events] == ["stopped"]
    assert client.services.store.turn(turn_id).status == "stopped"


def test_replies_run_side_by_side_for_a_whole_team_and_profile_limits_reach_a_process_own_kind():
    """Self-review (Q11): replies had the default 8 per organization; a profile limit for ``chat.turn`` did not reach
    ``chat.turn.local.p<id>``."""
    from lighthouse_poc.jobs.service import FairUse

    kind = chat_jobs.local_kind("abc123")
    assert FairUse().limits(chat_jobs.TURN_KIND) == (chat_jobs.PER_PERSON, chat_jobs.PER_ORG)
    assert chat_jobs.PER_ORG >= 50
    assert FairUse(kinds={"chat.turn": {"per_person": 1, "per_org": 4}}).limits(kind) == (1, 4)


def test_the_worker_uses_the_apps_own_store_before_its_first_chat():
    client, _, _ = _client()
    chat_jobs.use_runtime(None)
    client.services.chats.prepare_chat_turns()
    store, _agent = chat_jobs.runtime(client.services.profile, client.services.logger)
    assert store is client.services.store


# ------------------------------------------------------------------ open replies and the API's threads (X-83)
def test_open_replies_hold_no_thread_while_they_wait():
    """More open replies than there are request threads: another request is still answered."""
    import anyio
    import httpx

    agent = _Slow()
    client = _with(agent)
    session_id, turn_id = _turn(client)
    assert agent.started.wait(5)
    path = f"/api/sessions/{session_id}/turns/{turn_id}"

    async def go() -> int:
        limiter = anyio.to_thread.current_default_thread_limiter()
        limiter.total_tokens = 3
        transport = httpx.ASGITransport(app=client.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as api:
            async with anyio.create_task_group() as group:
                for _ in range(5):
                    group.start_soon(api.get, path)
                await anyio.sleep(0.5)  # all five are being followed
                with anyio.move_on_after(3) as waited:
                    status = (await api.get("/api/health")).status_code
                agent.go.set()  # ends the turn, and with it the five streams
        assert not waited.cancelled_caught, "a request waited behind the open replies"
        return status

    assert anyio.run(go) == 200


def _quiet_turn(client, status: str):
    services = client.services
    session = services.store.create("t", None, agent_id="claims_copilot")
    services.store.start_turn(session.session_id, "job-quiet", status, fresh=False)
    return session.session_id


def _follow(services, **kw) -> list[dict]:
    import asyncio

    async def go():
        return [event async for event in services.chats.follow_turn("job-quiet", **kw)]

    return asyncio.run(go())


def test_a_quiet_reply_is_read_less_and_less_often(monkeypatch):
    client = _with(_Slow())
    services = client.services
    _quiet_turn(client, "running")
    reads, turn = [], services.store.turn
    monkeypatch.setattr(services.store, "turn", lambda *a: reads.append(1) or turn(*a))
    monkeypatch.setattr(services.chats, "_job_state", lambda job_id: None)
    assert _follow(services, limit=3.0)[-1]["category"] == "turn_slow"
    assert len(reads) <= 9  # every 0.15 s would be 20


@pytest.mark.parametrize("status", ["queued", "running"])
def test_a_reply_whose_job_failed_ends_at_once(monkeypatch, status):
    from types import SimpleNamespace

    from lighthouse_poc.jobs import JobStatus

    client = _with(_Slow())
    services = client.services
    _quiet_turn(client, status)
    monkeypatch.setattr(services.chats, "_job_state", lambda job_id: SimpleNamespace(status=JobStatus.FAILED))
    started = time.monotonic()
    events = _follow(services, limit=30.0)
    assert events[-1]["category"] == "turn_failed" and time.monotonic() - started < 5
    assert services.store.turn("job-quiet").status == "failed"  # the conversation is not left "still replying"
