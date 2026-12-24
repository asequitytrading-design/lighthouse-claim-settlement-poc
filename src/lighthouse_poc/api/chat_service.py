"""Chat: the agents, a turn, its stream (X-116, moved from ``services``)."""

from __future__ import annotations
import asyncio
import time
from typing import AsyncIterator, Iterator
from starlette.concurrency import run_in_threadpool
from ..sessions.store import Message, _now
from .part import Part

# how often a quiet chat turn's job is asked whether it is still there (X-83)
JOB_ASKED_QUEUED, JOB_ASKED = 1.0, 2.0


class ChatService(Part):
    def __init__(self, app, copilot_factory):
        super().__init__(app)
        self._copilot_factory = copilot_factory
        self._copilot, self._copilot_stamp = None, None

    # ------------------------------------------------------------ chat
    @property
    def agents(self):
        """The agents this app has built (X-89), one per registry entry."""
        if getattr(self, "_agents", None) is None:
            from ..agents.runtimes import AgentPool

            self._agents = AgentPool(
                self.profile,
                self.logger,
                lambda agent_id: self.app.agent_registry.get(agent_id),
                lambda: self.app.config,
                lambda: self.app.cache,
            )
        return self._agents

    def agent(self, agent_id: str):
        """The agent of a registry entry, ready to answer."""
        from ..agents.runtimes import CLAIMS_COPILOT
        from ..platform.agent_registry import DEFAULT_AGENT_ID

        if self._copilot_factory is not None:  # an injected copilot (tests, embedding) stands in for its runtime
            entry = self.app.agent_registry.get(agent_id)
            if agent_id == DEFAULT_AGENT_ID or (entry is not None and entry.runtime == CLAIMS_COPILOT):
                if self._copilot is None:
                    self._copilot = self._copilot_factory()
                return self._copilot
        agent = self.agents.get(agent_id)
        if agent_id == DEFAULT_AGENT_ID:
            self._copilot = agent  # what the health check and the warm-up report
        return agent

    def copilot(self):
        from ..platform.agent_registry import DEFAULT_AGENT_ID
        from ..platform.live import live_stamp

        stamp = live_stamp(self.profile)
        if stamp != self._copilot_stamp:  # a model was saved: its route or price may be another one now
            self._copilot, self._copilot_stamp = None, stamp
        return self.agent(DEFAULT_AGENT_ID)

    def _forget_agents(self) -> None:
        """Rebuild on next use (new settings, a new approved prompt)."""
        self._copilot = None
        self.agents.clear()

    def chat(
        self,
        message: str,
        model: str | None = None,
        session_id: str | None = None,
        agent_id: str | None = None,
        owner: tuple[str | None, str | None] = (None, None),
        viewer: tuple[str | None, str | None] = (None, None),
    ) -> Iterator[dict]:
        """Start one agent turn: the events up to ``turn``, or an ``error`` that says why none was started. The
        rest of the reply comes from ``follow_turn`` (session, turn, model_call, ..., answer, usage, done).
        The agent comes from the Agent Registry; this app runs the agents whose runtime it has."""
        from ..platform.agent_registry import DEFAULT_AGENT_ID

        message = (message or "").strip()
        if not message:
            yield {"type": "error", "category": "validation", "message": "empty message"}
            return
        agent_id = agent_id or DEFAULT_AGENT_ID
        principal_id, org_id = owner  # recorded on new conversations (ADR-028, AC10)
        viewer_id, viewer_org = viewer  # enforced only: whose agents and conversations
        entry = self.app.agent_registry.get(agent_id)
        if entry is not None and viewer_id and not entry.visible_in(viewer_org):
            entry = None  # another organization's agent: as if not registered
        if entry is None or not entry.runnable:
            yield {
                "type": "error",
                "category": "agent_unavailable",
                "agent_id": agent_id,
                "message": f"agent {agent_id} is not registered or cannot run in this app",
            }
            return
        if self.app.gateway_agents.is_stopped(agent_id):
            yield {
                "type": "error",
                "category": "agent_stopped",
                "agent_id": agent_id,
                "message": f"agent {agent_id} is stopped by an administrator",
            }
            return
        session = self.app.store.get(session_id) if session_id else None
        if session is not None and not session.visible_to(viewer_id, viewer_org):
            yield {"type": "error", "category": "validation", "message": "conversation not found"}
            return
        if session is not None and session.agent_id != agent_id:
            yield {"type": "error", "category": "validation", "message": "this conversation belongs to another agent"}
            return
        if session is None:
            session = self.app.store.create(
                message[:60], model, agent_id=agent_id, principal_id=principal_id, org_id=org_id
            )
        before = len(session.messages)
        self.app.store.append(session.session_id, Message("user", message, _now()))
        yield {"type": "session", "session_id": session.session_id, "title": session.title}
        started = self.start_turn(session, agent_id, message, model, before, (principal_id, org_id))
        yield {"type": "turn", "job_id": started}  # the route goes on with follow_turn (X-83)

    def start_turn(self, session, agent_id: str, message: str, model: str | None, before: int, owner) -> str:
        """Queue the turn as a ``chat.turn`` job (Q11) and mark it waiting in the conversation; its job ID. A refusal
        (fair use) raises, and the event stream reports its catalogued notice."""
        from .. import chat_jobs
        from ..jobs import Requester

        self.ensure_chat_runtime()
        request = chat_jobs.ChatTurn(
            session_id=session.session_id,
            agent_id=agent_id,
            message=message,
            model=model,
            before=before,
            use_case=self._use_case_of(agent_id),
        )
        enqueued = self.app.job_service.enqueue(Requester(*owner), self.turn_kind(), request)  # a refusal: its notice
        self.app.store.start_turn(session.session_id, enqueued.job.job_id, "queued", fresh=False)
        self.app.wake_worker()
        return enqueued.job.job_id

    def _use_case_of(self, agent_id: str) -> str:
        """What the turn's model calls are tagged with: the agent's use case; the app's for the default agent."""
        from ..platform.agent_registry import DEFAULT_AGENT_ID

        entry = self.app.agent_registry.get(agent_id) if agent_id != DEFAULT_AGENT_ID else None
        return (entry.use_case_id if entry else None) or self.app.settings.use_case

    async def follow_turn(
        self, turn_id: str, after: int = 0, *, pause: float = 0.15, slowest: float = 0.75, limit: float = 900.0
    ) -> AsyncIterator[dict]:
        """The turn's events from the conversation store as they come (Q11), until it ended. The person may leave at
        any moment: the turn goes on in the worker, and the conversation shows it when they come back.

        Waiting holds no thread (X-83): only a read of the store or the job does, for as long as it takes. While
        nothing comes the reads slow down to ``slowest``, and the turn's job is asked whether it is still there."""
        clock = time.monotonic
        deadline, wait, ask_job_at = clock() + limit, pause, clock()
        while clock() < deadline:
            turn = await run_in_threadpool(self.app.store.turn, turn_id, after)
            events = turn.events if turn else []
            for event in events:
                after = event["seq"]
                yield event
            if turn is not None and not turn.open:
                return
            if events:
                wait = pause
            elif clock() >= ask_job_at:
                ask_job_at = clock() + (JOB_ASKED_QUEUED if turn is None or turn.status == "queued" else JOB_ASKED)
                ending = await run_in_threadpool(self._turn_without_worker, turn_id, after)
                if ending is not None:
                    yield ending
                    return
            await asyncio.sleep(wait)
            wait = min(wait * 1.5, slowest)
        yield {"type": "error", "category": "turn_slow", "message": "Still running: open the conversation later."}

    def _turn_without_worker(self, turn_id: str, after: int) -> dict | None:
        """How to end a turn whose job is over though nothing closed it (cancelled while it waited, refused, or a
        worker that could not write it down); None while the job runs or the turn has something left to read."""
        job = self._job_state(turn_id)
        if job is None or job.status.open:
            return None
        turn = self.app.store.turn(turn_id, after)  # the worker writes the turn before it finishes the job
        if turn is not None and (turn.events or not turn.open):
            return None
        stopped = job.status.value == "cancelled"
        if turn is not None:
            self.app.store.set_turn_status(turn_id, "stopped" if stopped else "failed")
        if stopped:
            return {"type": "stopped", "message": "Stopped: no answer was saved."}
        return {"type": "error", "category": "turn_failed", "message": "The reply could not be made."}

    def _job_state(self, job_id: str):
        with self.app.job_service.store.transaction() as tx:
            return tx.get(job_id)

    def prepare_chat_turns(self) -> None:
        """This process's own turn kind (conversations in a local SQLite file: only this process can run them), and
        the turns it left unfinished when it last stopped: they cannot go on, so they end and their jobs with them."""
        from .. import chat_jobs
        from ..jobs.model import JobStatus

        self.ensure_chat_runtime()  # this process's worker runs turns with this app's store and agent from the start
        if self._local_turns():
            chat_jobs.local_kind(self._instance)
        ended = self.app.store.end_open_turns("failed") if self._local_turns() else []
        for job_id in ended:
            with self.app.job_service.store.transaction() as tx:
                job = tx.get(job_id, lock=True)
                if job is not None and job.status.open:
                    tx.update(
                        job_id,
                        status=JobStatus.FAILED,
                        dedupe_key=None,
                        notice_code="job_interrupted",
                        finished_at=self.app.job_service.clock(),
                    )
                    tx.add_event(job_id, "failed")
        if ended:
            self.logger.warning("chat_turns_ended_at_start", extra={"count": len(ended)})

    def turn_kind(self) -> str:
        from .. import chat_jobs

        return chat_jobs.local_kind(self._instance).name if self._local_turns() else chat_jobs.CHAT_TURN

    def _local_turns(self) -> bool:
        return self.app.settings.session_store not in ("postgres", "lakebase")

    @property
    def _instance(self) -> str:
        if getattr(self, "_instance_id", None) is None:
            import uuid

            self._instance_id = uuid.uuid4().hex[:12]
        return self._instance_id

    def ensure_chat_runtime(self) -> None:
        """The app's embedded worker runs turns with this app's conversation store and agent (Q11)."""
        from .. import chat_jobs

        def of(agent_id: str):
            from ..platform.agent_registry import DEFAULT_AGENT_ID

            # only the default agent builds the copilot: another one must not depend on it
            return self.copilot() if agent_id == DEFAULT_AGENT_ID else self.agent(agent_id)

        chat_jobs.use_runtime(lambda: (self.app.store, of))
