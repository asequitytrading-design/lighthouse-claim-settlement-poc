"""Agent chat turns as background jobs (spec-async-jobs Q11).

A turn is a ``chat.turn`` job. The API checks the agent and the conversation, stores the person's message and queues
the turn; the worker runs the agent and writes each event it produces to the conversation store (``start_turn``,
``add_turn_event``, ``set_turn_status``), and the final answer as the assistant's message. The page streams the
turn by reading those events while it is open; if the person leaves, the turn still finishes and the conversation
shows it when they return. The job store keeps no conversation text: a turn's result is counts only.

Usage: each turn is tracked on its own thread (``tracked_run(..., per_thread=True)``, Q7), so turns run side by side
without the process-wide lock the request path needed. Stop cancels the job: the model or tool call already sent is
waited for, nothing more runs, no answer is saved and the turn ends ``stopped``. Never retried (a retry would call
the tools again); a worker that stops between events hands the turn on, which starts it again from the beginning.

Where it runs: the app's embedded worker uses the app's own conversation store and agent (``use_runtime``); a separate
worker service reads the store from ``LIGHTHOUSE_SESSION_STORE`` and takes turns only where that is Postgres or
Lakebase (a SQLite file is the app's own disk).
"""

from __future__ import annotations

import logging
import os
from typing import Any, Callable

from pydantic import BaseModel, Field

from .exceptions import ConfigurationError
from .jobs.context import JobCancelRequested, JobContext, WorkerStopping
from .jobs.kinds import REGISTRY, JobKind
from .logging_config import get_logger

CHAT_TURN = "chat.turn"
KEEP_DAYS = 1

LOG = get_logger("lighthouse_poc.chat_jobs")


class ConversationGone(ConfigurationError):
    """The turn's conversation was deleted, or is no longer the person's, before the worker took the turn."""


class ConversationStoreUnreachable(ConfigurationError):
    """A worker service cannot reach the app's conversation store (a SQLite file on the app's own disk)."""


class ChatTurn(BaseModel):
    session_id: str
    agent_id: str
    message: str = Field(min_length=1, max_length=20_000)
    model: str | None = None
    before: int = Field(ge=0)  # the conversation's messages before this turn's question: the agent's history
    use_case: str | None = None


# ------------------------------------------------------------------ what the worker uses (test seams)
_runtime: Callable[[], tuple[Any, Any]] | None = None


def use_runtime(provider: Callable[[], tuple[Any, Callable[[str], Any]]] | None) -> None:
    """The app's embedded worker runs turns with the app's own conversation store and agents (by agent ID); the API
    sets this at start. ``None``: build them from the profile, as a worker service does. The agent is built inside the turn, so
    an agent that cannot be built ends the turn with its own notice."""
    global _runtime
    _runtime = provider


def runtime(profile: Any, logger: logging.Logger) -> tuple[Any, Callable[[str], Any]]:
    """(conversation store, the agent of an agent ID) for a turn."""
    if _runtime is not None:
        return _runtime()
    from .platform.ops_jobs import once_per_profile

    mode = os.environ.get("LIGHTHOUSE_SESSION_STORE", "sqlite").lower()
    if mode not in ("postgres", "lakebase"):
        raise ConversationStoreUnreachable(
            "chat turns need the conversation store in Postgres or Lakebase to run in a worker service"
        )

    def build():
        from .sessions.factory import make_store

        store, cache, effective = make_store(mode, os.environ.get("LIGHTHOUSE_SQLITE_PATH", ""), logger)
        if effective != mode:
            raise ConversationStoreUnreachable(f"the conversation store is {effective}")
        return store, cache

    store, cache = once_per_profile(profile, "chat_store", build)
    from .agents.runtimes import pool_from_platform

    pool = once_per_profile(profile, "chat_agents", lambda: pool_from_platform(profile, logger, cache=cache))
    return store, pool.get


PER_PERSON = 3  # replies running at once per person (a few tabs), unless the profile says otherwise (jobs.kinds)
PER_ORG = 50  # per organization: every member can ask at once, as in the Playground (Q7)


# ------------------------------------------------------------------ the turn
def run_turn(ctx: JobContext, request: ChatTurn) -> dict[str, Any]:
    from .platform.usage_recorder import tracked_run
    from .sessions.store import Message, Session, _now, history_for_agent

    store, agent_of = runtime(ctx.profile, ctx.logger)
    turn_id = ctx.job.job_id
    session = store.get(request.session_id)
    if session is None or not session.visible_to(ctx.job.principal_id, ctx.job.org_id):
        if session is not None:  # no longer theirs: the turn ends, its conversation stays as it is
            store.set_turn_status(turn_id, "failed")
        raise ConversationGone(f"conversation {request.session_id} is gone")
    store.start_turn(session.session_id, turn_id, "running")
    earlier = Session(**{**session.__dict__, "messages": session.messages[: request.before]})
    answer, meta = None, {"tools": [], "model": request.model, "turn_id": turn_id}
    ended = "failed"
    try:
        with tracked_run(
            ctx.profile,
            ctx.logger,
            "app",
            per_thread=True,  # recorded when the turn ends, in the worker: nobody waits for it
            use_case_id=request.use_case,
        ):
            # inside: an agent that cannot be built here ends the turn with its notice
            agent = agent_of(request.agent_id)
            for event in agent.run(request.message, history=history_for_agent(earlier), model_key=request.model):
                data = event.as_dict()
                if event.type == "tool_result":
                    meta["tools"].append({k: data.get(k) for k in ("name", "status", "summary", "latency_ms")})
                elif event.type == "answer":
                    answer = data.get("text")
                    meta["citations"] = data.get("citations", [])
                elif event.type == "usage":
                    meta["usage"] = {k: v for k, v in data.items() if k != "type"}
                elif event.type == "guardrail":
                    meta.setdefault("guardrails", []).append(data.get("note"))
                store.add_turn_event(turn_id, data)
                ctx.raise_if_cancelled()  # between events: a call already sent is waited for
                if ctx.stopping:
                    raise WorkerStopping(f"job {turn_id} handed on: the worker is stopping")
        if answer:
            store.append(session.session_id, Message("assistant", answer, _now(), meta))
        ended = "done"
        return {"answered": bool(answer), "tools": len(meta["tools"])}
    except JobCancelRequested:
        ended = "stopped"
        store.add_turn_event(turn_id, {"type": "stopped", "message": "Stopped: no answer was saved."})
        raise
    except WorkerStopping:
        ended = "queued"  # the next worker starts it again
        raise
    except Exception as exc:  # the page shows the catalogued notice of this error (its class names, never its text)
        store.add_turn_event(
            turn_id,
            {
                "type": "error",
                "category": getattr(exc, "category", None) or "agent_failed",
                "message": "",
                "error_types": sorted({cls.__name__ for cls in type(exc).__mro__}),
            },
        )
        raise
    finally:
        store.set_turn_status(turn_id, ended)


def counts_view(result: dict) -> dict:
    return {"answered": bool(result.get("answered")), "tools": int(result.get("tools") or 0)}


TURN_KIND = REGISTRY.register(
    JobKind(
        CHAT_TURN,
        ChatTurn,
        label="Agent reply",
        permission="agent.invoke",
        handler=run_turn,
        result_kind="small",
        result_permission="agent.invoke",
        result_view=counts_view,
        keep_result_days=KEEP_DAYS,
        resource_type="agent",
        resource_id=lambda r: r.agent_id,
        retries=0,
        timeout_seconds=900,
        per_person=PER_PERSON,
        per_org=PER_ORG,
    )
)


def local_kind(instance: str) -> JobKind:
    """The turn kind of one app process whose conversations are in its own SQLite file (Q11 live run): another
    process sharing the job queue (a second app, a worker service) has its own file and could not run the turn, and
    a worker takes only the kinds it registered. Registered before the process's worker starts."""
    from dataclasses import replace

    name = f"{CHAT_TURN}.local.p{instance}"  # each part starts with a letter
    return REGISTRY.get(name) if name in REGISTRY else REGISTRY.register(replace(TURN_KIND, name=name))


def is_turn(kind: str) -> bool:
    return kind == CHAT_TURN or kind.startswith(f"{CHAT_TURN}.local.")
