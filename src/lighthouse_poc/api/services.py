"""Services behind the demo API (no HTTP here): chat, playground, models, usage, evals, health.

The Prompt Registry (api/registry.py) and evaluation runs (api/evaluations.py) are separate
services injected here; the usage dashboard aggregates in api/usage_dashboard.py.

Usage attribution: every chat turn runs inside tracked_run (activity `app`, use case from
settings), so the dashboard shows the calls per model like any other application. Chat turns
still use the process-wide tracker (ADR-015) and are serialised with one lock until they move to
the worker (Q11). Playground runs are ``playground.run`` jobs (Q7, ``lighthouse_poc.playground_jobs``):
each tags its calls with a tracker kept to its own thread, so many run at once without the lock.
"""

from __future__ import annotations

import asyncio
import logging
import re
import threading
import time
from dataclasses import dataclass
from typing import Any, AsyncIterator, Callable, Iterator

from starlette.concurrency import run_in_threadpool

from ..config import Profile, workspace_host
from ..platform.usage_recorder import FlushResult, UsageRecorder, tracked_run
from ..sessions.store import Message, SessionStore, _now
from .query_cache import ACCESS, CacheCounters, domains_of, reason_of
from .request_timing import record_cache, sql_timer, timed_sql
from .settings import AppSettings
import sys
from concurrent.futures import Future
from contextlib import contextmanager
from .. import telemetry

APP_ROLES = {"app"}
# how often a quiet chat turn's job is asked whether it is still there (X-83)
JOB_ASKED_QUEUED, JOB_ASKED = 1.0, 2.0
LISTED_STATUSES = {"approved", "candidate"}
STUDIO_SCORER_PROMPT = "studio_scorer_draft"  # also its evaluation spec
STUDIO_DATASET_PROMPT = "studio_dataset_draft"
PLAYGROUND_CASES = 200  # saved records offered as test cases
TRACE_RUNS = 200  # the latest evaluation runs whose experiments are searched for traces, and whose traces are placed


_RUN_FIELDS = (
    "job_id",
    "status",
    "notice_code",
    "queued_at",
    "started_at",
    "finished_at",
)  # a Playground run, as listed


class BackgroundRecorder(UsageRecorder):
    """Writes a turn's call events in a background thread, so the response is not held open
    by the SQL warehouse insert (a few seconds). Failures are logged by UsageRecorder."""

    def flush(self, records):
        if not records:
            return FlushResult("skipped", 0, "no calls recorded")
        threading.Thread(target=super().flush, args=(records,), name="usage-flush", daemon=True).start()
        return FlushResult("queued", 0, f"{len(records)} call events queued")


@dataclass
class CachedQuery:
    expires: float
    rows: list[dict]
    domains: frozenset[str] | None = None  # the domains of the tables it reads (PF3); None: unknown, any write drops it


@contextmanager
def _connected(open_connection):
    """``engine.connect()`` or ``engine.begin()`` with the wait for the connection timed on its own (X-113)."""
    with telemetry.span("db_connect", "warehouse connection"):
        context = open_connection()
        connection = context.__enter__()
    try:
        yield connection
    except BaseException:
        if not context.__exit__(*sys.exc_info()):
            raise
    else:
        context.__exit__(None, None, None)


class AppServices:
    def __init__(
        self,
        profile: Profile,
        settings: AppSettings,
        store: SessionStore,
        logger: logging.Logger,
        copilot_factory: Callable[[], Any] | None = None,
        model_factory: Callable[[str], Any] | None = None,
        query: Callable[[str], list[dict]] | None = None,
        host: str | None = None,
        cache: Any = None,
        store_factory: Callable[[str], tuple] | None = None,
        config_ttl: float = 60.0,
        registry_service: Any = None,
        evaluations: Any = None,
        cases: list[dict] | None = None,
        execute: Callable[[str], None] | None = None,
    ):
        self.profile, self.settings, self.store, self.logger = profile, settings, store, logger
        self.cache = cache
        self._store_factory = store_factory
        from ..agents.claims_copilot.agent import DEFAULT_MODEL
        from ..platform.app_config import AppConfig

        base_store = settings.session_store if settings.session_store in ("sqlite", "lakebase") else "sqlite"
        self.config = AppConfig(session_store=base_store, default_model=DEFAULT_MODEL)
        self._config_ttl = config_ttl
        self._config_read_at: float | None = None  # never read (monotonic time can be < TTL after boot)
        self.config_status = "defaults (no stored settings read yet)"
        self._copilot_factory = copilot_factory
        self._copilot, self._copilot_stamp = None, None
        self._model_factory = model_factory
        self._query_fn = timed_sql(query) if query else None  # PF0: every statement is counted per request
        self._engine = None
        self._engine_lock = threading.Lock()
        self._flights: dict[tuple[int, str], Future] = {}
        self._flight_lock = threading.Lock()
        self._generation = 0  # one more with each write that drops cached reads
        self._lock = threading.Lock()  # one tracked turn at a time (see module doc)
        self._jobs_lock = threading.RLock()  # job_service and job_feed are built once (job_feed builds job_service)
        self._cache: dict[str, CachedQuery] = {}
        self._cache_counters = CacheCounters()  # PF3: hits, misses and evictions with the reason
        self._refreshing: set[str] = set()
        self.host = host or workspace_host(profile, required=False)
        self._registry_service, self._evaluations, self._cases = registry_service, evaluations, cases
        self._traces = None  # RecentTraces, built on first use (A6)
        self._execute_fn = timed_sql(execute) if execute else None

    # ------------------------------------------------------------ chat
    @property
    def agents(self):
        """The agents this app has built (X-89), one per registry entry."""
        if getattr(self, "_agents", None) is None:
            from ..agents.runtimes import AgentPool

            self._agents = AgentPool(
                self.profile,
                self.logger,
                lambda agent_id: self.agent_registry.get(agent_id),
                lambda: self.config,
                lambda: self.cache,
            )
        return self._agents

    def agent(self, agent_id: str):
        """The agent of a registry entry, ready to answer."""
        from ..agents.runtimes import CLAIMS_COPILOT
        from ..platform.agent_registry import DEFAULT_AGENT_ID

        if self._copilot_factory is not None:  # an injected copilot (tests, embedding) stands in for its runtime
            entry = self.agent_registry.get(agent_id)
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
        entry = self.agent_registry.get(agent_id)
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
        if self.gateway_agents.is_stopped(agent_id):
            yield {
                "type": "error",
                "category": "agent_stopped",
                "agent_id": agent_id,
                "message": f"agent {agent_id} is stopped by an administrator",
            }
            return
        session = self.store.get(session_id) if session_id else None
        if session is not None and not session.visible_to(viewer_id, viewer_org):
            yield {"type": "error", "category": "validation", "message": "conversation not found"}
            return
        if session is not None and session.agent_id != agent_id:
            yield {"type": "error", "category": "validation", "message": "this conversation belongs to another agent"}
            return
        if session is None:
            session = self.store.create(
                message[:60], model, agent_id=agent_id, principal_id=principal_id, org_id=org_id
            )
        before = len(session.messages)
        self.store.append(session.session_id, Message("user", message, _now()))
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
        enqueued = self.job_service.enqueue(Requester(*owner), self.turn_kind(), request)  # a refusal: its notice
        self.store.start_turn(session.session_id, enqueued.job.job_id, "queued", fresh=False)
        self.wake_worker()
        return enqueued.job.job_id

    def _use_case_of(self, agent_id: str) -> str:
        """What the turn's model calls are tagged with: the agent's use case; the app's for the default agent."""
        from ..platform.agent_registry import DEFAULT_AGENT_ID

        entry = self.agent_registry.get(agent_id) if agent_id != DEFAULT_AGENT_ID else None
        return (entry.use_case_id if entry else None) or self.settings.use_case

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
            turn = await run_in_threadpool(self.store.turn, turn_id, after)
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
        turn = self.store.turn(turn_id, after)  # the worker writes the turn before it finishes the job
        if turn is not None and (turn.events or not turn.open):
            return None
        stopped = job.status.value == "cancelled"
        if turn is not None:
            self.store.set_turn_status(turn_id, "stopped" if stopped else "failed")
        if stopped:
            return {"type": "stopped", "message": "Stopped: no answer was saved."}
        return {"type": "error", "category": "turn_failed", "message": "The reply could not be made."}

    def _job_state(self, job_id: str):
        with self.job_service.store.transaction() as tx:
            return tx.get(job_id)

    def prepare_chat_turns(self) -> None:
        """This process's own turn kind (conversations in a local SQLite file: only this process can run them), and
        the turns it left unfinished when it last stopped: they cannot go on, so they end and their jobs with them."""
        from .. import chat_jobs
        from ..jobs.model import JobStatus

        self.ensure_chat_runtime()  # this process's worker runs turns with this app's store and agent from the start
        if self._local_turns():
            chat_jobs.local_kind(self._instance)
        ended = self.store.end_open_turns("failed") if self._local_turns() else []
        for job_id in ended:
            with self.job_service.store.transaction() as tx:
                job = tx.get(job_id, lock=True)
                if job is not None and job.status.open:
                    tx.update(
                        job_id,
                        status=JobStatus.FAILED,
                        dedupe_key=None,
                        notice_code="job_interrupted",
                        finished_at=self.job_service.clock(),
                    )
                    tx.add_event(job_id, "failed")
        if ended:
            self.logger.warning("chat_turns_ended_at_start", extra={"count": len(ended)})

    def turn_kind(self) -> str:
        from .. import chat_jobs

        return chat_jobs.local_kind(self._instance).name if self._local_turns() else chat_jobs.CHAT_TURN

    def _local_turns(self) -> bool:
        return self.settings.session_store not in ("postgres", "lakebase")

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

        chat_jobs.use_runtime(lambda: (self.store, of))

    # ------------------------------------------------------------ playground
    # ------------------------------------------------------------ playground (Q7: playground.run jobs)
    def start_playground(self, requester, models: list[str], prompt: str, system: str | None = None):
        """A ``playground.run`` job: the person's text to each model, as it is (no prompt of the platform)."""
        from .. import playground_jobs

        messages = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": prompt}]
        run = playground_jobs.PlaygroundRun(
            mode="text",
            calls=[playground_jobs.PlaygroundCall(model=key, messages=messages) for key in models],
            input=prompt,
            use_case=self.settings.use_case,
        )
        return self.job_service.enqueue(requester, playground_jobs.PLAYGROUND_RUN, run)

    def start_playground_prompt(
        self,
        requester,
        model: str,
        prompt_name: str,
        case_id: str | None = None,
        user_input: str | None = None,
        variables: dict | None = None,
        version: str | None = None,
    ):
        """A ``playground.run`` job for one prompt version on one model, exactly as its evaluation would send it.

        Prepared here, at once (a wrong request is refused before anything waits): ``version`` None means the
        published version (@champion, fails closed when unset), a number a registered version in development; the
        template is always resolved here, never taken from the client. The use case's hard gates are applied when
        the result is opened (``playground_item``)."""
        from .. import playground_jobs
        from ..agent import case_user_message
        from ..prompt_eval import chat_messages
        from ..prompts import PromptResolver

        if version:
            prompt = PromptResolver(self.registry_service.registry, prompt_name).resolve(str(version))
            label = prompt.label
        else:
            label, prompt = self.registry_service.published_template(prompt_name)
        spec = self._spec_for(prompt_name)
        adapter = spec.adapter if spec else "chat_prompt"
        case = self._case(prompt_name, case_id) if case_id else None
        if adapter == "claim_settlement":
            if case:
                user_input = case_user_message(
                    case["case_id"],
                    case["product_segment"],
                    case["claim_narrative"],
                    case["submitted_documents"],
                    case["policy_or_benefit_context"],
                )
            if not (user_input or "").strip():
                raise ValueError("choose a synthetic case or enter an input")
            rendered = prompt.format(**(variables or {}))
            messages = (list(rendered) if isinstance(rendered, list) else [{"role": "system", "content": rendered}]) + [
                {"role": "user", "content": user_input}
            ]
        else:
            inputs = dict(case["inputs"]) if case else dict(variables or {})
            missing = sorted(prompt.variables - set(inputs))
            if missing:
                raise ValueError(f"fill in the prompt variables: {', '.join(missing)}")
            if not prompt.variables:
                if not (user_input or "").strip() and not case:
                    raise ValueError("choose a golden case or enter an input")
                inputs = inputs or {"input": user_input}
            messages = chat_messages(prompt, inputs)
            user_input = messages[-1]["content"]
        run = playground_jobs.PlaygroundRun(
            mode="prompt",
            calls=[playground_jobs.PlaygroundCall(model=model, messages=messages)],
            input=user_input,
            prompt_name=prompt_name,
            prompt_version=label,
            published=not version,
            case_id=case_id,
            use_case=self.settings.use_case,
        )
        return self.job_service.enqueue(requester, playground_jobs.PLAYGROUND_RUN, run)

    def playground_history(self, requester, limit: int, offset: int) -> dict:
        """The person's own Playground runs, newest first, without text (their summaries)."""
        from .. import playground_jobs

        page = self.job_service.list(
            requester, kind=playground_jobs.PLAYGROUND_RUN, limit=limit, offset=offset, mine=True
        )
        return {
            "runs": [
                {
                    **{k: v for k, v in job.as_dict().items() if k in _RUN_FIELDS},
                    "summary": job.result,  # the kind's summary_view: models and statuses, no text
                }
                for job in page.items
            ],
            "total": page.total,
            "limit": page.limit,
            "offset": page.offset,
        }

    def playground_item(self, requester, job_id: str) -> dict:
        """One of the person's own runs with what each model answered, and for a prompt run the use case's hard gates
        on each answer (the gates in force now)."""
        from .. import playground_jobs

        job = self.job_service.own(requester, playground_jobs.PLAYGROUND_RUN, job_id)
        item: dict[str, Any] = {k: v for k, v in job.as_dict().items() if k in _RUN_FIELDS}
        result = job.result
        if result is None:  # waiting, running, failed, or cleared after KEEP_DAYS
            return {**item, "result": None, "kept_days": playground_jobs.KEEP_DAYS}
        if result.get("mode") == "prompt" and result.get("prompt_name"):
            spec = self._spec_for(result["prompt_name"])
            try:
                case = self._case(result["prompt_name"], result["case_id"]) if result.get("case_id") else None
            except ValueError:  # the case left the golden set since: the gates run without it
                case = None
            answers = []
            for answer in result.get("results") or []:
                if answer.get("status") == "ok":
                    output = answer.get("output")
                    answer = {
                        **answer,
                        "validation": (
                            {"json": False, "issues": ["Output is not a JSON object"]}
                            if output is None
                            else self._gate_check(spec, case, output)
                        ),
                    }
                answers.append(answer)
            result = {**result, "results": answers}
        return {**item, "result": result}

    def _spec_for(self, prompt_name: str):
        """The rules of the prompt's use case: its evaluation spec, or for a use case made in the app its
        gates (scorers belong to its configurations). None: the prompt belongs to no use case."""
        from ..exceptions import ConfigurationError
        from ..platform.use_cases import UseCaseNotFound
        from ..rubric import load_spec

        name = prompt_name.rsplit(".", 1)[-1]
        try:
            return load_spec(name)
        except ConfigurationError:
            pass
        try:
            return self.eval_configs.base(name, prompt_name)[0] if self.eval_configs is not None else None
        except (UseCaseNotFound, ConfigurationError):
            return None

    def _gate_check(self, spec, case: dict | None, output: dict) -> dict:
        """The use case's hard gates on one output (what the evaluation would block on)."""
        from ..agent import output_issues
        from ..rubric import evaluate_criterion

        if spec is None:
            return {"json": True, "gates": [], "issues": [], "claim_contract": False}
        if spec.adapter == "claim_settlement":  # the assistant's own contract (+ claim ID and segment)
            issues = (
                output_issues(output, case and case["case_id"], case and case["product_segment"])
                if ("benefit_determination" in output or "claim_id" in output)
                else []
            )
        else:
            issues = []
        gates = []
        for criterion in spec.hard_gates:
            score = evaluate_criterion(
                criterion, (case or {}).get("inputs", {}), output, (case or {}).get("expectations", {})
            )
            gates.append({"name": criterion.name, "passed": score.value >= 1.0, "detail": score.rationale})
            if score.value < 1.0 and spec.adapter != "claim_settlement":
                issues.append(f"{criterion.name}: {score.rationale}")
        return {
            "json": True,
            "gates": gates,
            "issues": issues,
            "claim_contract": spec.adapter == "claim_settlement",
            "benefit_determination": output.get("benefit_determination"),
            "spec": spec.name,
        }

    def _case(self, prompt_name: str, case_id: str) -> dict:
        found = next((c for c in self.cases(prompt_name) if c["case_id"] == case_id), None)
        if found is None:
            raise ValueError(f"unknown case {case_id}")
        return found

    def cases(self, prompt_name: str | None = None) -> list[dict]:
        """Cases for the Playground: the claims assistant uses the 40 synthetic claim files; any
        other use case uses its golden set (inputs = the prompt variables)."""
        spec = self._spec_for(prompt_name) if prompt_name else None
        if spec is not None and spec.adapter != "claim_settlement":
            from ..prompt_eval import case_id as record_case_id, load_records

            records = self._saved_cases(spec.name) if spec.source == "platform" else load_records(spec)[0]
            return [
                {
                    "case_id": record_case_id(r, i),
                    "inputs": r["inputs"],
                    "expectations": r.get("expectations") or {},
                    "label": next((str(v)[:70] for v in r["inputs"].values() if isinstance(v, str)), ""),
                }
                for i, r in enumerate(records)
            ]
        return self._claim_cases()

    def _saved_cases(self, use_case: str) -> list[dict]:
        """Records of the golden set of a use case made in the app, else of its first dataset."""
        if not self.datasets_available():
            return []
        saved = sorted(self.datasets_service.list([use_case]), key=lambda d: not d.get("golden"))
        return self.datasets_service.records(saved[0]["name"])[:PLAYGROUND_CASES] if saved else []

    def known_records(self, use_case: str) -> list[dict]:
        """Records a scorer can be tried on: the use case's saved golden set, else its first dataset, else its seed
        file. Empty when there is none; the claims assistant's seed cases have no expected outputs."""
        from ..exceptions import ConfigurationError
        from ..prompt_eval import load_records
        from ..rubric import load_spec

        saved = self._saved_cases(use_case)
        if saved or self._app_use_case(use_case) is not None:
            return saved
        try:
            spec = load_spec(use_case)
        except ConfigurationError:  # a use case with several prompts has no file of its own name
            return []
        return load_records(spec)[0] if spec.adapter == "chat_prompt" else []

    def _claim_cases(self) -> list[dict]:
        """Synthetic claim cases (data/synthetic_claim_cases.jsonl) for the Playground."""
        if self._cases is None:
            import json
            from ..config import PROJECT_ROOT

            path = PROJECT_ROOT / "data" / "synthetic_claim_cases.jsonl"
            self._cases = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
        return self._cases

    # ------------------------------------------------------------ prompt registry and evaluations
    @property
    def registry_service(self):
        if self._registry_service is None:
            from .registry import PromptRegistryService

            self._registry_service = PromptRegistryService(
                self.profile,
                self.logger,
                eval_runs=lambda name, version: self.evaluations.runs_for_version(name, version),
                eval_configs=lambda: self.eval_configs,
                registered=lambda name: self.experiment_view and self.experiment_view.prompt_registered(name),
                evidence=self._enqueue_release,
            )
        return self._registry_service

    @property
    def traces(self):
        """Recent MLflow traces (Observability → Traces, spec-workspace-v2 A6)."""
        if self._traces is None:
            from .traces import RecentTraces, experiment_link, mlflow_search

            on_databricks = str(self.profile.tracking_uri or "").startswith("databricks")
            self._traces = RecentTraces(
                mlflow_search,
                self._trace_experiments,
                experiment_link(self.host if on_databricks else None, self.profile.tracking_uri),
                self.logger,
            )
        return self._traces

    def traces_of_visible_runs(self, result: dict, sees_prompt: Callable[[str | None], bool]) -> dict:
        """``result`` of ``traces.recent`` with the traces of evaluation runs whose prompt is seen (X-76)."""
        from .traces import only_runs, unscoped_refused

        try:
            runs = self.evaluations.runs(TRACE_RUNS)
        except Exception as exc:
            self.logger.warning("trace_scope_unavailable", extra={"error_type": type(exc).__name__})
            return unscoped_refused()
        return only_runs(result, {str(r["run_id"]) for r in runs if sees_prompt(r.get("prompt_name"))})

    def _trace_experiments(self) -> list[str]:
        """The profile's experiment and the experiments of the latest evaluation runs."""
        import mlflow

        found = []
        experiment = mlflow.get_experiment_by_name(self.profile.experiment)
        if experiment is not None:
            found.append(str(experiment.experiment_id))
        try:
            found += [str(r["experiment_id"]) for r in self.evaluations.runs(TRACE_RUNS) if r.get("experiment_id")]
        except Exception as exc:  # platform store behind or unreachable: the profile's experiment still lists
            self.logger.warning("trace_experiments_from_runs_unavailable", extra={"error_type": type(exc).__name__})
        return found

    @property
    def evaluations(self):
        if self._evaluations is None:
            from .evaluations import EvaluationService

            self._evaluations = EvaluationService(
                lambda sql, ttl=60.0: self._query(sql, ttl),
                self._obs,
                self._mkt,
                self.logger,
                host=self.host,
                queries=lambda: self.queries,
            )
        return self._evaluations

    @property
    def job_service(self):
        """Background jobs (Q2/Q4): the operational store with PgQueuer when configured, else in memory (QD-9)."""
        service = getattr(self, "_job_service", None)
        if service is not None:
            return service
        with self._jobs_lock:  # the first requests come together (list and stream): one service for all of them
            if getattr(self, "_job_service", None) is None:
                from ..jobs import build_job_service
                from ..jobs.access import access_from_runtime

                access = access_from_runtime(getattr(self, "access_runtime", None))
                service = build_job_service(self.profile, access=access, logger=self.logger)
                service.on_change(self._job_changed)
                self._job_service = service
            return self._job_service

    @property
    def job_feed(self):
        """Live job updates (Q4, QD-7): one wake-up hub per process, NOTIFY on the operational store if there is one."""
        feed = getattr(self, "_job_feed", None)
        if feed is not None:
            return feed
        with self._jobs_lock:
            if getattr(self, "_job_feed", None) is None:
                from ..jobs.feed import JobFeed, JobWakeups
                from ..platform.ops_store import OpsStore

                ops = OpsStore.configured(self.profile.ops_store)
                self._job_feed = JobFeed(self.job_service, JobWakeups(ops, self.logger))
            return self._job_feed

    # ------------------------------------------------------------ evaluations as jobs (Q6)
    def start_evaluation(self, requester, request: dict):
        """An ``eval.run`` job (the route checked the prompt, model, dataset and spec first); the same request while
        the first waits or runs returns the first job."""
        from .. import eval_jobs

        return self.job_service.enqueue(requester, eval_jobs.EVAL_RUN, request)

    def start_evaluations(self, requester, requests: list[dict]) -> list:
        """One ``eval.run`` job per request, all queued or none (X-87)."""
        from .. import eval_jobs

        return self.job_service.enqueue_all(requester, eval_jobs.EVAL_RUN, requests)

    def evaluation_running(self, prompt: str, number: str | None = None) -> bool:
        """Is an evaluation of this prompt (or of this version) waiting or running, whoever started it."""
        from .. import eval_jobs

        prefix = eval_jobs.version_resource(prompt, number) if number is not None else f"{prompt}@"
        return any(
            (job.resource_id or "") == prefix if number is not None else (job.resource_id or "").startswith(prefix)
            for job in self.job_service.open_jobs(eval_jobs.EVAL_RUN)
        )

    def run_traces(
        self, requester, run_id: str, prompt_name: str, *, cases: int | None = None, reload: bool = False
    ) -> dict:
        """The run's traces from its newest ``eval.traces`` job (the route checked that the person sees the prompt).

        - one waits or runs: ``loading`` with its ID;
        - it succeeded: its result, while fresh: 30 days when every case has its trace, ten minutes when the load was
          partial or empty (traces arrive late), then loaded again;
        - it failed or was cancelled: ``skipped`` with its catalogued notice; loaded again only when asked
          (``reload``), never on every read (Q6 review);
        - none yet (a run from before Q6 or from the CLI), its result cleared, or ``reload``: a new load starts."""
        from datetime import datetime, timedelta, timezone

        from .. import eval_jobs
        from ..jobs import JobStatus
        from .errors import notice_for_code

        newest = next(iter(self.job_service.for_resource(eval_jobs.EVAL_TRACES, "eval_run", run_id, limit=1)), None)
        if newest is not None and newest.status.open:
            return {"status": "loading", "traces": [], "job_id": newest.job_id}
        if newest is not None and not reload:
            if newest.status is JobStatus.SUCCEEDED and newest.result is not None:
                kept = newest.result
                life = (
                    timedelta(days=eval_jobs.TRACES_KEEP_DAYS)
                    if kept.get("complete")
                    else timedelta(minutes=eval_jobs.PARTIAL_KEEP_MINUTES)
                )
                if (newest.finished_at or datetime.min.replace(tzinfo=timezone.utc)) >= datetime.now(
                    timezone.utc
                ) - life:
                    return {**kept, "job_id": newest.job_id, "can_reload": True}
            elif newest.status is not JobStatus.SUCCEEDED:
                notice = notice_for_code(newest.notice_code or "job_failed", newest.job_id)
                return {
                    "status": "skipped",
                    "detail": (notice or {}).get("title", "The traces could not be loaded"),
                    "notice": notice,
                    "traces": [],
                    "job_id": newest.job_id,
                    "can_reload": True,
                }
        return self.load_run_traces(requester, run_id, prompt_name, cases=cases)

    def load_run_traces(self, requester, run_id: str, prompt_name: str, *, cases: int | None = None) -> dict:
        """Start loading a run's traces (one load at a time per run): first open, a stale result, a person's
        *Load again*, or a review decision that added its feedback to the traces."""
        from .. import eval_jobs

        started = self.job_service.enqueue(
            requester, eval_jobs.EVAL_TRACES, {"run_id": run_id, "prompt_name": prompt_name, "cases": cases}
        )
        return {"status": "loading", "traces": [], "job_id": started.job.job_id}

    def start_worker(self):
        """The embedded worker (``worker.mode: embedded``), started once; None in other modes (Q10, QD-8)."""
        if getattr(self, "_worker", None) is None:
            from ..jobs import start_embedded

            self.prepare_chat_turns()  # before the worker reads its kinds

            self._worker = start_embedded(self.profile, self.job_service, self.logger)
        return self._worker

    def wake_worker(self) -> None:
        """A request came in: the embedded worker runs its schedules again until its idle stop (Q10)."""
        worker = getattr(self, "_worker", None)
        if worker is not None and not worker.running:
            worker.wake()

    def enqueue_operation(self, requester, kind: str, payload: dict | None = None):
        """A platform operation as a job (Q10): ``ops_jobs`` registers its kinds; the worker runs it."""
        import lighthouse_poc.platform.ops_jobs  # noqa: F401 - registers the kinds before the first enqueue

        return self.job_service.enqueue(requester, kind, payload or {})

    def _enqueue_release(self, record) -> str:
        """An approval's evidence (``release.record``), asked as the reviewer in the prompt's organization."""
        from dataclasses import asdict

        from ..jobs import Requester

        who = Requester(record.reviewer_principal_id, record.org_id)
        return self.enqueue_operation(who, "release.record", {"record": asdict(record)}).job.job_id

    def stop_worker(self) -> None:
        worker = getattr(self, "_worker", None)
        if worker is not None:
            worker.stop()

    def _job_changed(self, job) -> None:
        """An evaluation finished in this process (the embedded worker): drop cached eval queries and registry
        listings so the run shows at once. A worker service elsewhere: the caches' own expiry (60 s) applies."""
        from ..dataset_jobs import DATASET_ADD, DATASET_CREATE, GOLDEN_ADOPT
        from ..eval_jobs import EVAL_RUN

        if job.kind == EVAL_RUN and not job.status.open:
            self._eval_job_done(job)
        if job.kind in (DATASET_CREATE, DATASET_ADD, GOLDEN_ADOPT) and not job.status.open:
            self.dataset_job_done(job.result)

    def dataset_job_done(self, result: dict | None) -> None:
        """A worker wrote a dataset (Q9): drop the cached dataset reads and its kept records, so the app shows it at
        once. Called when such a job ends in this process and when its person reads it (a worker service elsewhere)."""
        self._invalidate(frozenset({"datasets"}), "job_done")
        forget = getattr(getattr(self, "_datasets_service", None), "forget", None)
        if forget is not None:
            forget((result or {}).get("name"))

    def _eval_job_done(self, job) -> None:
        """A run finished: drop cached eval queries and registry listings so it shows at once."""
        self._invalidate(frozenset({"evaluations"}), "job_done")
        if self._registry_service is not None:
            self._registry_service.invalidate()

    def eval_options(self, prompt_name: str | None = None) -> dict:
        """What the Run evaluation dialog offers: models, judge, the spec and its golden set."""
        from ..config import PROJECT_ROOT
        from ..rubric import load_spec
        from ..exceptions import ConfigurationError

        name = prompt_name or self.profile.prompt_name or ""
        short = name.rsplit(".", 1)[-1]
        spec_info: dict = {"name": short, "available": False}
        try:
            spec = load_spec(short)
            cases = None
            if spec.dataset_path and spec.dataset_path.exists():
                cases = sum(1 for line in spec.dataset_path.read_text(encoding="utf-8").splitlines() if line.strip())
            spec_info = {
                "name": spec.name,
                "available": True,
                "scorer_version": spec.scorer_version,
                "dataset": str(spec.dataset_path.relative_to(PROJECT_ROOT))
                if spec.dataset_path
                else f"mlflow:{spec.dataset_name}",
                "dataset_version": getattr(spec, "dataset_version", None),
                "cases": cases,
                "hard_gates": [c.name for c in spec.hard_gates],
                "rubric": [c.name for c in spec.rubric],
                "judges": spec.judge_kinds(),
                "pass_threshold": spec.scoring.pass_threshold,
            }
        except ConfigurationError as exc:
            spec_info["reason"] = f"no evaluation spec config/evals/{short}.yaml ({exc})"
            if self._app_use_case(short) is not None:  # evaluated with what its configuration fixes
                spec_info["configurations"] = short
        models = self.models()
        default = self.profile.default_app_model
        if default in self.profile.models and default not in {m["key"] for m in models}:
            models.insert(
                0,
                {
                    "key": default,
                    "model_service": self.profile.models[default].request_model() or default,
                    "status": "profile default",
                    "default": False,
                },
            )
        datasets = []
        if spec_info.get("available") and self.datasets_available():
            datasets = [d for d in self.datasets_service.list([spec_info["name"]]) if not d.get("golden")]
            spec_info["golden"] = self.datasets_service.golden_status(spec_info["name"])
        return {
            "prompt_name": name,
            "spec": spec_info,
            "models": models,
            "default_model": default,
            "judge_model": self.profile.default_judge_model,
            "profile": self.settings.profile,
            "datasets": datasets,
        }

    @property
    def datasets_service(self):
        """The dataset store, built like the worker's (``dataset_service.build_dataset_store``, Q9)."""
        if getattr(self, "_datasets_service", None) is None:
            from ..dataset_service import build_dataset_store
            from ..platform.saved_datasets import keeps_datasets

            query, execute = self.platform_sql()  # own tables: uncached reads; MLflow datasets: a 5 s cache
            self._datasets_service = build_dataset_store(
                self.profile,
                self.logger,
                query if keeps_datasets(self.profile) else (lambda sql: self._query(sql, 5)),
                execute,
                lambda use_case: self.experiments.experiment_id_of(use_case),
                self._org_of_use_case,
                self._experiment_id,
                lambda: self.queries,
            )
        return self._datasets_service

    def _org_of_use_case(self, use_case: str) -> str:
        from ..access.model import DEFAULT_ORG_ID
        from .org_scope import locate

        store = getattr(getattr(self, "access_runtime", None), "store", None)
        return locate(store, "usecase", use_case)[0] if store is not None else DEFAULT_ORG_ID

    def use_case_shapes(self, cases: list[dict] | None = None) -> list[dict]:
        """Every use case with what a dataset record must fit: its input variables and output fields."""
        if cases is None:
            cases = [u for u in self.use_cases() if not u.get("error")]
        return [self._spec_shape(u) for u in cases] + self._app_shapes()

    @staticmethod
    def _spec_shape(u: dict) -> dict:
        return {
            "name": u["name"],
            "use_case": u.get("use_case") or u["name"],
            "label": None,
            "input_variables": u["dataset"]["input_variables"],
            "output_fields": u.get("output_fields") or [],
            "seed": True,
        }

    def _app_shapes(self) -> list[dict]:
        return [
            {
                "name": u["name"],
                "use_case": u["name"],
                "label": u["label"],
                "input_variables": u["variables"],
                "output_fields": u["output_fields"],
                "seed": False,
                "decision_field": u["decision_field"],
                "field_meanings": u.get("field_meanings") or {},
            }
            for u in (self.experiments.in_app() if self.experiments is not None else [])
        ]

    def _app_use_case(self, name: str) -> dict | None:
        return next((u for u in self._app_shapes() if u["name"] == name), None)

    def prompt_use_cases(self, owns: Callable[[str, str], bool] | None = None) -> tuple[list[dict], dict | None]:
        """(use cases a prompt can belong to, notice): what its text must use and contain, and whether
        the use case has its prompt. ``owns(resource_type, name)``: only the organization's. The notice says
        that the use cases made in the app could not be read."""
        from ..builtin_gates import GateSettings, builtin_gates
        from ..cli import qualify_prompt_name
        from .errors import CATALOG

        mine = owns or (lambda kind, name: True)
        found = [
            {
                **self._spec_shape(u),
                "adapter": u["adapter"],
                "prompt_name": u["prompt_name"],
                "versions": u["prompt"]["versions"],
                "registered": u["prompt"]["registered"],
                "gates": [g["name"] for g in u["hard_gates"]],
                "decision_field": None,
            }
            for u in self.use_cases()
            if not u.get("error") and mine("usecase", u["name"])
        ]
        try:
            in_app, notice = [u for u in self._app_shapes() if mine("usecase", u["name"])], None
        except Exception as exc:  # the platform tables: the specs still list, and the page says so
            err = CATALOG.classify(exc)
            self.logger.warning(
                "prompt_use_cases_incomplete", extra={"reference": err.reference, "error_type": type(exc).__name__}
            )
            in_app, notice = [], err.body()["detail"]
        registered = {p["name"]: p for p in self.registry_service.list_prompts()} if in_app else {}
        for u in in_app:
            name = qualify_prompt_name(self.profile.prompt_name, u["name"])
            gates = builtin_gates(GateSettings(tuple(u["output_fields"]), u["decision_field"]))
            found.append(
                {
                    **u,
                    "adapter": "chat_prompt",
                    "prompt_name": name,
                    "registered": name in registered,
                    "versions": registered.get(name, {}).get("versions") or 0,
                    "gates": [g.name for g in gates],
                }
            )
        try:
            states = self.experiments.states() if self.experiments is not None else {}
        except Exception:  # an index without states (or the tables behind 0021): none retired
            states = {}
        for u in found:  # a prompt of this name that another organization owns
            u["name_taken"] = u["registered"] and not mine("prompt", u["prompt_name"])
            group = u.get("use_case") or u["name"]
            u["retired"] = any((states.get(n) or {}).get("status") == "retired" for n in {u["name"], group})  # ADR-037
        return found, notice

    def check_template(self, use_case: str, template: str) -> bool:
        """False: no such use case. ValueError when the template needs a variable the use case does not
        provide, or still has starter text; a use case made in the app without declared inputs is not checked."""
        from ..guidance import starter_text_left

        left = starter_text_left(template)
        if left:
            raise ValueError(f"Replace the starter text that is still in the prompt: {', '.join(left)}")
        spec = next((u for u in self.use_cases() if u["name"] == use_case and not u.get("error")), None)
        if spec is not None and spec["adapter"] != "chat_prompt":
            return True
        shape = self._spec_shape(spec) if spec else self._app_use_case(use_case)
        if shape is None:
            return False
        provided = shape["input_variables"]
        unknown = sorted(set(re.findall(r"{{\s*(\w+)\s*}}", template)) - set(provided))
        if unknown and (provided or shape["seed"]):
            raise ValueError(f"variables {unknown} are not inputs of {use_case} ({', '.join(provided)})")
        return True

    def dataset_use_case(self, name: str) -> dict | None:
        """The use case a saved dataset belongs to."""
        shapes = {s["name"]: s for s in self.use_case_shapes()}
        return shapes.get(self.datasets_service.use_case_of(name, list(shapes)) or "")

    def datasets_available(self) -> bool:
        """False where evaluation datasets have no store (local profiles on open-source MLflow)."""
        from ..exceptions import DatasetStoreUnavailable

        try:
            _ = self.datasets_service
        except DatasetStoreUnavailable:
            return False
        return True

    def _experiment_id(self) -> str:
        import mlflow

        name = self.profile.experiment
        found = mlflow.get_experiment_by_name(name)
        return found.experiment_id if found else mlflow.create_experiment(name)

    def datasets(self) -> list[dict]:
        """Every dataset an evaluation can use: each use case's golden set + UC datasets."""
        return self.datasets_listing()["datasets"]

    def datasets_listing(self) -> dict:
        """datasets() plus the use cases a dataset can be made for, and a user-facing ``notice`` when the
        saved ones could not be read: the seed files are still listed, and the page says the rest is missing."""
        from .errors import CATALOG

        cases = [u for u in self.use_cases() if not u.get("error")]
        notice, shapes = None, []
        try:
            shapes = self.use_case_shapes(cases)  # loading them again cost every listing a second round
            uc_sets = self.datasets_service.list([s["name"] for s in shapes], strict=True)
        except Exception as exc:
            err = CATALOG.classify(exc)
            self.logger.warning(
                "datasets_listing_incomplete",
                extra={"reference": err.reference, "error_code": err.code, "error_type": type(exc).__name__},
            )
            if err.code == "datasets_unavailable":  # expected on local profiles: nothing failed
                notice = {
                    **err.body()["detail"],
                    "severity": "info",
                    "message": "The golden-set seed files from the code are listed below. " + err.message,
                }
            else:
                notice = {
                    **err.body()["detail"],
                    "title": f"{err.title}: saved golden datasets are not shown",
                    "message": "Only the golden-set seed files from the code are listed below; the "
                    "saved golden datasets could not be loaded. " + err.message,
                }
            uc_sets = []
        adopted = {d["use_case"] for d in uc_sets if d.get("golden") and d.get("adopted")}
        seeds = [
            {
                "name": f"golden:{u['name']}",
                "short_name": f"{u['name']} seed file",
                "use_case": u["name"],
                "source": "golden_set",
                "records": u["dataset"]["cases"],
                "version": u["dataset"]["version"],
                "path": u["dataset"]["source"],
            }
            for u in cases
            if u["name"] not in adopted
        ]
        return {"datasets": seeds + uc_sets, "use_cases": shapes, "notice": notice}

    def golden_source(self, use_case_name: str) -> dict:
        """What adopting the golden set writes: the reviewed seed file's records, where they come from, the inputs."""
        use_case = self._use_case(use_case_name)
        return {
            "records": self.dataset(use_case_name)["records"],
            "source": use_case["dataset"]["source"],
            "input_variables": use_case["dataset"]["input_variables"],
        }

    def adopt_golden(self, use_case_name: str, user: str | None = None) -> dict:
        found = self.golden_source(use_case_name)
        return self.datasets_service.adopt_golden(
            use_case_name, found["records"], found["source"], found["input_variables"], user
        )

    def default_dataset(self, use_case_name: str) -> str | None:
        """The run's dataset when none is chosen: the owned golden set once adopted, else the seed file."""
        status = self.datasets_service.golden_status(use_case_name)
        return status["name"] if status["adopted"] else None

    def dataset_records(self, name: str) -> dict:
        if name.startswith("golden:"):
            return self.dataset(name[len("golden:") :])
        records = self.datasets_service.records(name)
        from ..prompt_eval import case_id as record_case_id

        log = self.datasets_service.change_log(name)
        current = f"v{int(log[-1]['dataset_version'])}" if log else "unversioned"
        return {
            "spec": None,
            "label": f"mlflow:{name}",
            "version": current,
            "records": [{"case_id": record_case_id(r, i), **r} for i, r in enumerate(records)],
        }

    def dataset_version_label(self, dataset: str | None, version: str | None) -> str | None:
        """digest:<8> recorded on a run -> "v3" when the change log knows that digest."""
        if not (dataset and version and str(version).startswith("digest:") and str(dataset).startswith("mlflow:")):
            return None
        try:
            rows = self._query(
                self.queries.dataset_version_for_digest(dataset[len("mlflow:") :], version[len("digest:") :]), ttl=60
            )
        except Exception:
            return None
        return f"v{int(rows[0]['dataset_version'])}" if rows else None

    def _use_case(self, name: str) -> dict:
        found = next((u for u in self.use_cases() if u["name"] == name and not u.get("error")), None)
        if found is None:
            raise ValueError(f"unknown use case {name}")
        return found

    def scorer_pass_rates(self, use_cases: list[str]) -> list[dict]:
        return self._query(self.queries.latest_scorer_results(use_cases), 30)

    def _latest_runs(self) -> dict[str, dict]:
        """Latest evaluation run per prompt (one query)."""
        try:
            rows = self._query(self.queries.latest_run_per_prompt(), ttl=30)
        except Exception as exc:
            self.logger.warning("latest_runs_unavailable", extra={"error_type": type(exc).__name__})
            return {}
        return {r["prompt_name"]: r for r in rows}

    def eval_check(self, prompt_name: str, version: str | None, dataset: str | None) -> dict:
        """Before a run: does the dataset (golden set or UC dataset) fit this prompt version?"""
        from ..prompts import PromptResolver
        from .datasets import compatibility

        use_case = self._use_case(prompt_name.rsplit(".", 1)[-1])
        prompt = PromptResolver(self.registry_service.registry, prompt_name).resolve(str(version)) if version else None
        variables = sorted(prompt.variables) if prompt is not None else use_case["dataset"]["input_variables"]
        if use_case["adapter"] == "claim_settlement":  # the assistant builds its own user message
            variables = use_case["dataset"]["input_variables"]
        dataset = dataset or self.default_dataset(use_case["name"])
        records = self.dataset(use_case["name"])["records"] if not dataset else self.datasets_service.records(dataset)
        result = compatibility(variables, records, use_case["output_fields"])
        if prompt is not None and use_case["adapter"] == "chat_prompt" and not prompt.variables:
            result["warnings"].append(
                "this prompt version has no {{variables}}: each record's inputs are sent as JSON in the user message"
            )
        return {**result, "dataset": dataset or f"golden:{use_case['name']}", "version": version}

    @property
    def experiments(self):
        """Use cases as MLflow experiments (ADR-030); None on a profile without platform tables."""
        if getattr(self, "_experiments", None) is None:
            if self.profile.platform is None:
                return None
            from ..platform.use_cases import build_use_case_experiments

            self._experiments = build_use_case_experiments(
                self.profile, self.logger, *self.platform_sql(), lambda: self.queries
            )
        return self._experiments

    @property
    def eval_configs(self):
        """Saved evaluation configurations (US5); None without platform tables."""
        if getattr(self, "_eval_configs", None) is None:
            if self.experiments is None or self.scorer_review is None:
                return None
            from ..platform.eval_configs import build_eval_configs

            self._eval_configs = build_eval_configs(
                self.profile,
                self.logger,
                *self.platform_sql(),
                experiments=self.experiments,
                scorers=self.scorer_review.repository,
            )
        return self._eval_configs

    @property
    def experiment_view(self):
        """What a use case's experiment shows in MLflow (X-20); None without platform tables."""
        if getattr(self, "_experiment_view", None) is None:
            if self.experiments is None or self.scorer_review is None:
                return None
            from ..platform.experiment_view import ExperimentView

            self._experiment_view = ExperimentView(
                self.profile,
                self.logger,
                self.experiments,
                self.platform_sql()[0],
                lambda: self.queries,
                self.scorer_review.repository.load,
            )
        return self._experiment_view

    @property
    def scorer_review(self):
        """Custom scorers: files, versions, check and decision (US4); None without platform tables."""
        if getattr(self, "_scorer_review", None) is None:
            if self.profile.platform is None:
                return None
            from ..platform.scorer_repository import ScorerRepository
            from ..platform.scorer_review import JudgeMirror, ScorerReview
            from ..platform.scorer_store import build_scorer_store
            from ..scorer_check import ScorerChecker
            from ..experiment_assets import judge_model_for

            query, execute = self.platform_sql()
            self._scorer_review = ScorerReview(
                ScorerRepository(
                    build_scorer_store(self.profile.platform), query, execute, lambda: self.queries, self.logger
                ),
                ScorerChecker(self.profile, self.logger),
                JudgeMirror(lambda: judge_model_for(self.profile), self.logger),
            )
        return self._scorer_review

    def studio_prompt(self, prompt_name: str = STUDIO_SCORER_PROMPT):
        """The published version of a studio prompt; StudioNotPublished when no version was approved (ADR-010)."""
        from ..cli import qualify_prompt_name
        from ..exceptions import StudioNotPublished
        from .registry import PUBLISHED_ALIAS

        name = qualify_prompt_name(self.profile.prompt_name, prompt_name)
        if self.registry_service.champion(name) is None:
            raise StudioNotPublished(f"{name}@{PUBLISHED_ALIAS} is not set")
        return self.registry_service.published_template(name)[1]

    def start_scorer_draft(self, requester, use_case: str, org_id: str, request: str, kind: str, current: str):
        """A ``studio.scorer_draft`` job (Q8), prepared here at once: the studio prompt is published and its agent not
        stopped, or the request is refused before anything waits. Nothing is saved; calls are charged to the
        organization and recorded under the studio's own use case."""
        from .. import studio_jobs
        from ..agents.use_case_studio.scorer_drafter import current_text
        from ..guidance import use_case_context

        prompt = self.studio_prompt()
        self.refuse_stopped(prompt.name.rsplit(".", 1)[-1])
        shape = next((s for s in self.use_case_shapes() if s["name"] == use_case), {})
        built_in = [g.name for g in self.eval_configs.base(use_case)[0].hard_gates]
        existing = [r["name"] for r in self.scorer_review.repository.list(org_id, use_case)]
        wanted = studio_jobs.ScorerDraftRequest(
            use_case=use_case,
            org_id=org_id,
            prompt=studio_jobs.PromptRef.of(prompt),
            model=self.profile.default_app_model,
            request=request,
            kind=kind,
            described=use_case_context(
                shape.get("label") or use_case.replace("_", " "),
                shape.get("field_meanings") or {},
                self._records_or_none(use_case),
            ),
            output_fields=list(shape.get("output_fields") or ()),
            existing=[*built_in, *existing],
            current=current_text(current) if current.strip() else "",
            changing=bool(current.strip()),
            decision_field=shape.get("decision_field"),
        )
        return self.job_service.enqueue(requester, studio_jobs.SCORER_DRAFT, wanted)

    def example_records(self, use_case: str) -> list[dict]:
        """Records that show what kind of value each field holds, for the upload template; also those of a seed
        file no scorer can be tried on. Empty when there is none."""
        from ..exceptions import ConfigurationError
        from ..prompt_eval import load_records
        from ..rubric import load_spec

        found = self._records_or_none(use_case)
        if found or self._app_use_case(use_case) is not None:
            return found
        try:
            return load_records(load_spec(use_case))[0]
        except ConfigurationError:
            return []

    def _records_or_none(self, use_case: str) -> list[dict]:
        """``known_records`` where they only help: without them the studio still works."""
        try:
            return self.known_records(use_case)
        except Exception as exc:
            self.logger.warning(
                "known_records_unavailable", extra={"use_case": use_case, "error_type": type(exc).__name__}
            )
            return []

    def scorer_suggestion(self, use_case: str, shape: dict) -> dict | None:
        """The scorer that fits the use case's records, ready to start from; None when nothing speaks for one."""
        from ..guidance import suggest_scorer

        found = suggest_scorer(
            self._records_or_none(use_case), shape.get("output_fields") or [], shape.get("decision_field")
        )
        return {"kind": found.kind, "content": found.content, "explanation": found.explanation} if found else None

    def refuse_stopped(self, prompt_name: str) -> None:
        """A studio agent that is stopped or paused drafts nothing (AG7). It calls with the platform's own key, so the
        gateway cannot tell it apart."""
        if not self.gateway_agents.enabled:
            return
        from ..exceptions import AgentStopped

        agent = next(
            (
                e
                for e in self.agent_registry.entries()[0]
                if not e.retired and e.version is not None and e.version.prompt_name == prompt_name
            ),
            None,
        )
        if agent is not None and (agent.status == "paused" or self.gateway_agents.is_stopped(agent.agent_id)):
            raise AgentStopped(f"agent {agent.agent_id} is stopped or paused")

    def start_records_draft(
        self,
        requester,
        use_case: str,
        org_id: str,
        sample: list[dict],
        drafted: list[dict],
        scenario: str,
        count: int,
        wish: str,
    ):
        """A ``studio.records_draft`` job (US8, Q8): golden records for one scenario, reviewed like an upload when the
        job ends. ``sample``: the upload and the records of the dataset they go into; ``drafted``: proposals not saved
        yet. Prepared here: the published prompt, and a sample with a record the model may see (identifiers are
        refused at once, ``SampleReader.request``). Nothing is saved."""
        from .. import studio_jobs
        from ..agents.use_case_studio.dataset_drafter import SampleReader
        from ..guidance import use_case_context

        prompt = self.studio_prompt(STUDIO_DATASET_PROMPT)
        self.refuse_stopped(prompt.name.rsplit(".", 1)[-1])
        shape = next(s for s in self.use_case_shapes() if s["name"] == use_case)
        variables, fields = shape["input_variables"], shape["output_fields"]
        fixed = {}  # what the gates demand of every output
        for gate in self.eval_configs.base(use_case)[0].hard_gates:
            if gate.type == "non_decision" and gate.options.get("required"):
                fixed[gate.options["field"]] = "Not determined"
            elif gate.type == "field_equals":
                fixed[gate.options["field"]] = gate.options["value"]
        described = use_case_context(
            shape.get("label") or use_case.replace("_", " "), shape.get("field_meanings") or {}, []
        )
        SampleReader(sample, variables).request(scenario, count, described, fields, fixed, drafted, wish)  # refuses now
        wanted = studio_jobs.RecordsDraftRequest(
            use_case=use_case,
            org_id=org_id,
            prompt=studio_jobs.PromptRef.of(prompt),
            model=self.profile.default_app_model,
            sample=sample,
            drafted=drafted,
            scenario=scenario,
            count=count,
            wish=wish,
            variables=list(variables),
            output_fields=list(fields),
            fixed=fixed,
            described=described,
            decision_field=shape.get("decision_field"),
        )
        return self.job_service.enqueue(requester, studio_jobs.RECORDS_DRAFT, wanted)

    def own_job(self, requester, kinds: tuple[str, ...], job_id: str) -> dict:
        """One of the person's own jobs of ``kinds`` with its whole result and, when it ended badly, its notice (Q8, Q9).
        Anyone else's job, also with ``job.view.all``, or one of another kind is not found."""
        from ..jobs.errors import JobNotFound
        from .errors import notice_for_code

        fields = (*_RUN_FIELDS, "kind", "progress", "message", "result", "resource_type", "resource_id")
        for kind in kinds:
            try:
                job = self.job_service.own(requester, kind, job_id)
            except JobNotFound:
                continue
            notice = notice_for_code(job.notice_code, job.job_id) if job.notice_code else None
            return {**{k: v for k, v in job.as_dict().items() if k in fields}, "notice": notice}
        raise JobNotFound(f"job {job_id} not found")

    def studio_job(self, requester, kinds: tuple[str, ...], job_id: str, use_case: str) -> dict:
        """One of the person's own Studio or scorer jobs on ``use_case`` (Q8); one on another use case (whose access
        the route did not check) is not found."""
        from ..jobs.errors import JobNotFound

        found = self.own_job(requester, kinds, job_id)
        if found.get("resource_id") != use_case:
            raise JobNotFound(f"job {job_id} not found")
        return found

    def use_cases(self) -> list[dict]:
        """Evaluation specs (config/evals/*.yaml) as use cases: how each is scored and its golden
        set, plus whether a prompt is registered for it. Specs are reviewed config, read-only here."""
        from ..cli import qualify_prompt_name
        from ..config import PROJECT_ROOT
        from ..exceptions import ConfigurationError
        from ..prompt_eval import load_records
        from ..rubric import SPEC_DIR, load_spec

        registered = {p["name"]: p for p in self.registry_service.list_prompts()}
        specs = sorted(SPEC_DIR.glob("*.yaml"))
        # one query each for every use case's golden set and latest run (not one per use case);
        # where datasets have no store (local profiles), use cases are listed without them
        datasets_ok = self.datasets_available()
        uc_sets = self.datasets_service.list([p.stem for p in specs]) if datasets_ok else []
        golden = {d["use_case"]: d for d in uc_sets if d.get("golden")}
        latest = self._latest_runs()
        out = []
        for path in specs:
            try:
                spec = load_spec(path.stem)
            except ConfigurationError as exc:
                out.append({"name": path.stem, "error": str(exc)})
                continue
            try:
                records, label = load_records(spec)
            except ConfigurationError as exc:
                records, label = [], f"unavailable ({exc})"
            name = qualify_prompt_name(self.profile.prompt_name, spec.prompt_name)
            input_keys = sorted({k for r in records for k in r.get("inputs", {})})
            output_fields = next(
                (list(c.options.get("fields", [])) for c in spec.hard_gates if c.type == "required_fields"), []
            )
            prompt = registered.get(name)
            out.append(
                {
                    "name": spec.name,
                    "use_case": spec.use_case,
                    "adapter": spec.adapter,
                    "prompt_name": name,
                    "scorer_version": spec.scorer_version,
                    "source": str(path.relative_to(PROJECT_ROOT)),
                    "prompt": {
                        "registered": bool(prompt),
                        "versions": prompt.get("versions") if prompt else 0,
                        "published_version": prompt.get("published_version") if prompt else None,
                    },
                    "golden": {
                        "available": datasets_ok,
                        "name": self.datasets_service.golden_name(spec.name) if datasets_ok else None,
                        "exists": spec.name in golden,
                        "adopted": bool(golden.get(spec.name, {}).get("adopted")),
                        "version": golden.get(spec.name, {}).get("version"),
                        "records": golden.get(spec.name, {}).get("records"),
                    },
                    "latest_run": latest.get(name),
                    "latest_version": prompt.get("latest_version") if prompt else None,
                    "dataset": {
                        "label": label,
                        "version": spec.dataset_version,
                        "cases": len(records),
                        "source": str(spec.dataset_path.relative_to(PROJECT_ROOT))
                        if spec.dataset_path
                        else f"mlflow:{spec.dataset_name}",
                        "input_variables": input_keys,
                        "expectation_keys": sorted({k for r in records for k in (r.get("expectations") or {})}),
                    },
                    "output_fields": output_fields,
                    "hard_gates": [{"name": c.name, "type": c.type, **c.options} for c in spec.hard_gates],
                    "rubric": [{"name": c.name, "type": c.type, "weight": c.weight, **c.options} for c in spec.rubric],
                    "judges": {k: v for k, v in spec.judges.items() if v},
                    "scoring": {
                        "rubric_weight": spec.scoring.rubric_weight,
                        "judge_weight": spec.scoring.judge_weight,
                        "pass_threshold": spec.scoring.pass_threshold,
                    },
                }
            )
        return out

    def dataset(self, spec_name: str) -> dict:
        """One golden set's records (synthetic data only)."""
        from ..prompt_eval import case_id as record_case_id, load_records
        from ..rubric import load_spec

        spec = load_spec(spec_name)
        records, label = load_records(spec)
        return {
            "spec": spec.name,
            "label": label,
            "version": spec.dataset_version,
            "records": [
                {
                    "case_id": record_case_id(r, i),
                    "inputs": r.get("inputs", {}),
                    "expectations": r.get("expectations") or {},
                    "tags": r.get("tags") or {},
                }
                for i, r in enumerate(records)
            ],
        }

    def cli_context(self) -> dict:
        """Values the Developer CLI page fills into its commands (no secrets)."""
        from ..platform.runtime import platform_names

        try:
            names = platform_names(self.profile)
            prefix, catalog = names.prefix, names.catalog
        except Exception:
            prefix, catalog = None, None
        name = self.profile.prompt_name or ""
        return {
            "profile": self.settings.profile,
            "prompt_name": name,
            "prompt_short": name.rsplit(".", 1)[-1],
            "schema": name.split(".")[1] if name.count(".") == 2 else None,
            "catalog": catalog,
            "platform_prefix": prefix,
            "default_model": self.profile.default_app_model,
            "judge_model": self.profile.default_judge_model,
            "use_case": self.settings.use_case,
        }

    def prompt_published(self) -> None:
        """A version was published from the UI: rebuild the copilot on its next turn so the
        handoff tool loads the new @champion now, not after its cache expires."""
        with self._lock:
            self._forget_agents()
        self.logger.info("copilot_reset_after_publish")

    def _recorder(self) -> UsageRecorder:
        return BackgroundRecorder(self.profile, self.logger)

    def _model(self, key: str):
        if self._model_factory:
            return self._model_factory(key)
        from ..gateway import build_chat_model

        return build_chat_model(self.profile, key, self.logger)

    # ------------------------------------------------------------ models
    @property
    def offered_models(self):
        """Models a person may start something with: routed here and not retired."""
        from ..platform.model_admin import OfferedModels

        return OfferedModels(self.profile)

    def models(self, apply: bool = True) -> list[dict]:
        from ..agents.claims_copilot.agent import DEFAULT_MODEL, price_function
        from ..platform.model_admin import catalog_entries

        price = price_function(self.profile)
        listed = []
        for entry in catalog_entries(self.profile):
            if not (set(entry.roles) & APP_ROLES) or entry.status not in LISTED_STATUSES:
                continue
            if entry.key not in self.profile.models:
                continue
            listed.append(
                {
                    "key": entry.key,
                    "model_service": entry.model_service,
                    "family": entry.family,
                    "status": entry.status,
                    "input_usd_per_1m": price(entry.key, 1_000_000, 0),
                    "output_usd_per_1m": price(entry.key, 0, 1_000_000),
                    "default": entry.key == (self.config.default_model if apply else DEFAULT_MODEL),
                }
            )
        return listed

    # ------------------------------------------------------------ usage and evals (Unity Catalog)
    def _query(self, sql: str, ttl: float = 60.0) -> list[dict]:
        cached = self._cache.get(sql)
        if cached and cached.expires > time.monotonic():
            self._cache_counters.hit()
            record_cache(hits=1)
            return cached.rows
        self._cache_counters.miss()
        record_cache(misses=1)
        if cached:  # it was there, and too old
            self._count_evicted("expired", 1)
        return self._shared_read(sql, ttl)

    def _shared_read(self, sql: str, ttl: float) -> list[dict]:
        """Identical reads that arrive together run once (X-108). A write in between starts a new generation: a
        read asked for after it never gets an answer from before it, and that answer is not cached."""
        with self._flight_lock:
            generation = self._generation
            flight = self._flights.get((generation, sql))
            leads = flight is None
            if leads:
                flight = self._flights[(generation, sql)] = Future()
        if not leads:
            return flight.result()
        try:
            rows = self._query_fn(sql) if self._query_fn else self._warehouse(sql)
        except BaseException as exc:
            flight.set_exception(exc)
            raise
        else:
            if generation == self._generation:
                self._cache[sql] = CachedQuery(time.monotonic() + ttl, rows, domains_of(sql))
            flight.set_result(rows)
            return rows
        finally:
            with self._flight_lock:
                self._flights.pop((generation, sql), None)

    def _query_swr(self, sql: str, ttl: float = 60.0) -> list[dict]:
        """Stale-while-revalidate: after the first load, answer from the cache at once and,
        once it is older than ttl, refresh it in the background (one refresh at a time)."""
        cached = self._cache.get(sql)
        if cached is None:
            return self._query(sql, ttl)
        self._cache_counters.hit()
        record_cache(hits=1)  # answered from the cache, fresh or stale
        if cached.expires <= time.monotonic() and sql not in self._refreshing:
            self._refreshing.add(sql)

            def refresh():
                try:
                    rows = self._query_fn(sql) if self._query_fn else self._warehouse(sql)
                    self._cache[sql] = CachedQuery(time.monotonic() + ttl, rows, domains_of(sql))
                except Exception as exc:  # keep serving the previous rows
                    self.logger.warning("background_refresh_failed", extra={"error_type": type(exc).__name__})
                finally:
                    self._refreshing.discard(sql)

            threading.Thread(target=refresh, name="swr-refresh", daemon=True).start()
        return cached.rows

    def _run_write(self, sql: str) -> None:
        """One write statement on the SQL warehouse; what it does to the cached reads is for the caller."""
        from sqlalchemy import text

        if self._execute_fn is not None:
            self._execute_fn(sql)
        elif self._query_fn is not None:  # injected reads (tests, offline): never write to a real warehouse
            from ..exceptions import ConfigurationError

            raise ConfigurationError("no SQL writer configured")
        else:
            with sql_timer(), _connected(self._warehouse_engine().connect) as connection:
                connection.execute(text(sql.replace(":", "\\:")))

    def _execute(self, sql: str) -> None:
        """A write statement on the SQL warehouse (change log rows); drops the cached reads of the domains it writes."""
        self._run_write(sql)
        self._invalidate(domains_of(sql), "write")

    def _execute_access(self, sql: str) -> None:
        """The access store's writes (sessions, people, bindings, audit; PF3): they drop nothing the features cache."""
        self._run_write(sql)
        self._invalidate(frozenset({ACCESS}), "write")

    def _invalidate(self, domains: frozenset[str] | None, cause: str) -> None:
        """Drop the cached reads that read a table of ``domains`` (and those of unknown domains); ``None``: all of them."""
        with self._flight_lock:
            self._generation += 1
        dropped = [
            sql
            for sql, entry in list(self._cache.items())
            if domains is None or getattr(entry, "domains", None) is None or entry.domains & domains
        ]
        for sql in dropped:
            self._cache.pop(sql, None)
        self._count_evicted(reason_of(domains, cause), len(dropped))

    def _count_evicted(self, reason: str, count: int) -> None:
        self._cache_counters.evicted(reason, count)
        record_cache(evicted=count, reason=reason)

    def platform_sql(self) -> tuple:
        """Uncached (query, execute) on the platform store: access control must never read a cached
        session or binding (ADR-028). A write drops the cached reads of the domains of the tables it writes (PF3)."""
        return (self._query_fn or self._warehouse), self._execute

    def access_sql(self) -> tuple:
        """The access store's (query, execute) (PF3): uncached reads as above, and writes that drop only the ``access``
        domain of the cached reads. The features' own stores use ``platform_sql``: their writes drop their domains."""
        return (self._query_fn or self._warehouse), self._execute_access

    def _warehouse_engine(self):
        """The one engine of this process: built once, also when the first requests arrive together (X-108)."""
        from ..platform.runtime import platform_names, warehouse_engine

        if self._engine is None:
            with self._engine_lock:
                if self._engine is None:
                    self._engine = warehouse_engine(self.profile, platform_names(self.profile), self.logger)
        return self._engine

    def _warehouse(self, sql: str) -> list[dict]:
        """One read. A read whose connection turns out to be gone is tried once more on a new one; anything that
        could write is never repeated."""
        from sqlalchemy import text

        from ..platform.connection import lost_connection

        again = sql.lstrip().lower().startswith(("select", "with", "show", "describe"))
        while True:
            try:
                with sql_timer(), _connected(self._warehouse_engine().connect) as connection:
                    try:
                        return [dict(r._mapping) for r in connection.execute(text(sql))]
                    except Exception as exc:
                        if lost_connection(exc):
                            connection.invalidate()  # not back into the pool
                        raise
            except Exception as exc:
                if not (again and lost_connection(exc)):
                    raise
                again = False
                self.logger.warning("warehouse_read_retried", extra={"error_type": type(exc).__name__})

    def _obs(self) -> str:
        from ..platform.runtime import platform_names

        names = platform_names(self.profile)
        return f"{names.catalog}.{names.observability}"

    def usage_summary(self, hours: int = 24, use_case: str | None = None, org_id: str | None = None) -> dict:
        hours = max(1, min(int(hours), 24 * 90))
        use_case = _safe(use_case) if use_case else None
        q = self.queries
        by_model = self._query(q.usage_by_model(hours, use_case, org_id))
        by_activity = self._query(q.usage_by_activity(hours, use_case, org_id))
        timeline = self._query(q.usage_timeline(hours, use_case, org_id))
        return {
            "hours": hours,
            "by_model": by_model,
            "by_activity": by_activity,
            "timeline": timeline,
            "dashboard_url": self.settings.dashboard_url,
        }

    def usage_recent(self, limit: int = 50, org_id: str | None = None) -> list[dict]:
        return self._query(self.queries.usage_recent(limit, org_id), ttl=15)

    def chargeback(self, days: int = 90, org_id: str | None = None) -> list[dict]:
        """Calls, tokens and cost per organization and month (AC9)."""
        return self._query_swr(self.queries.org_chargeback(days, org_id), ttl=300)

    def eval_runs(self, limit: int = 50) -> list[dict]:
        return self.evaluations.runs(limit)

    def eval_runs_page(
        self,
        limit: int = 10,
        offset: int = 0,
        prompt: list[str] | None = None,
        version: list[str] | None = None,
        model: list[str] | None = None,
        verdict: list[str] | None = None,
    ) -> dict:
        """Runs table page (R14): filters before paging, total for "x-y of N", facets for the filters."""
        from ..platform.queries import RunFilters

        filters = RunFilters.of(prompt or (), version or (), model or (), verdict or ())
        page = self.evaluations.runs_page(filters, limit, offset)
        try:
            page["facets"] = self.evaluations.run_facets()
        except Exception as exc:  # filters are a convenience; the page still renders
            self.logger.warning("run_facets_unavailable", extra={"error_type": type(exc).__name__})
            page["facets"] = {"prompt": [], "version": [], "model": [], "verdict": []}
        return page

    @property
    def agent_registry(self):
        """Agent Registry (ADR-026): registered agents from the platform tables, cached for a minute;
        the built-in default entry when the tables cannot be read."""
        if getattr(self, "_agent_registry", None) is None:
            from ..platform.agent_registry import AgentRegistry

            self._agent_registry = AgentRegistry(lambda sql: self._query(sql, ttl=60), self.queries, self.logger)
        return self._agent_registry

    def fresh_agents(self) -> tuple[list, dict]:
        """The registry read now: before a change that depends on who uses something."""
        from ..platform.agent_registry import AgentRegistry

        return AgentRegistry(lambda sql: (self._query_fn or self._warehouse)(sql), self.queries, self.logger).entries()

    @property
    def releases(self):
        """prompt_release (revision 0020, ADR-038): written on publish, agent changes and retirements."""
        if getattr(self, "_releases", None) is None:
            from ..platform.agent_registry import AgentRegistry
            from ..platform.prompt_release import TABLE, PromptReleases, PromptReleaseWriter
            from ..platform.runtime import platform_names
            from .platform_view import resolve_prompt

            def writer():
                names = platform_names(self.profile)
                mkt = f"{names.catalog}.{names.marketplace}"
                return PromptReleaseWriter(f"{mkt}.{TABLE}", self.queries.dialect, decisions=f"{mkt}.release_decision")

            def entries():  # uncached: an agent saved a moment ago is included
                return AgentRegistry(
                    lambda sql: (self._query_fn or self._warehouse)(sql), self.queries, self.logger
                ).entries()[0]

            def model_of_run(prompt: str, run_id: str | None) -> str | None:
                if not run_id:
                    return None
                return next(
                    (
                        r.get("model_key")
                        for r in self.evaluations.runs_for_version(prompt, None)
                        if r.get("run_id") == run_id
                    ),
                    None,
                )

            self._releases = PromptReleases(
                writer,
                self.execute_all,
                entries,
                lambda short: resolve_prompt(self.profile, short),
                lambda name: self.registry_service.versions(name),
                self.logger,
                model_of_run,
            )
        return self._releases

    @property
    def gateway_agents(self):
        """Agents and their keys in the AI gateway (revision 0022, ADR-039); switched off without gateway.admin."""
        if getattr(self, "_gateway_agents", None) is None:
            from ..platform.agent_registry import AgentRegistry
            from ..platform.gateway_agents import gateway_agents_for

            def query(sql: str) -> list[dict]:  # uncached: a save a moment ago is included
                return (self._query_fn or self._warehouse)(sql)

            self._gateway_agents = gateway_agents_for(
                self.profile,
                lambda: AgentRegistry(query, self.queries, self.logger).entries(),
                query,
                self.execute_all,
                lambda name: f"{self._mkt()}.{name}",
                lambda: self.queries.dialect,
                self.logger,
            )
        return self._gateway_agents

    def execute_all(self, statements: list[str]) -> None:
        """One change of several statements (agent create / edit / delete). Postgres: one transaction;
        warehouses without transactions: in the given order (callers order them so readers never see a
        half-written agent). Drops cached reads."""
        from sqlalchemy import text

        if self._execute_fn is not None or self._query_fn is not None:
            for sql in statements:
                self._execute(sql)
            return
        engine = self._warehouse_engine()
        if getattr(self.queries.dialect, "transactional_ddl", False):
            engine = engine.execution_options(isolation_level="READ COMMITTED")
        with sql_timer(len(statements)), _connected(engine.begin) as connection:
            for sql in statements:
                connection.execute(text(sql.replace(":", "\\:")))  # ':' in values is not a bind parameter
        found = [domains_of(sql) for sql in statements]
        self._invalidate(None if any(d is None for d in found) else frozenset().union(*found), "write")

    def agent_version_numbers(self, agent_id: str) -> list[int]:
        rows = (self._query_fn or self._warehouse)(self.queries.agent_version_numbers(agent_id))
        return [int(r["version"]) for r in rows]

    @property
    def queries(self):
        """Named platform queries (PlatformStore port) in the profile's SQL dialect."""
        if getattr(self, "_queries", None) is None:
            from ..platform.queries import queries_for

            self._queries = queries_for(self.profile)
        return self._queries

    def eval_run(self, run_id: str) -> dict:
        from ..guidance import run_findings

        found = self.evaluations.run(run_id)
        if found:
            run = found["run"]
            run["dataset_version_label"] = self.dataset_version_label(
                run.get("dataset_name"), run.get("dataset_version")
            )
            found["findings"] = run_findings(found["criteria"], self._template_of(run))
        return found

    def _template_of(self, run: dict) -> str | None:
        """The prompt text a run used; None for a draft, or when the registry does not answer (a finding less)."""
        if not str(run.get("prompt_version") or "").isdigit():
            return None
        try:
            return next(
                (
                    v.get("template")
                    for v in self.registry_service.versions(run["prompt_name"])
                    if str(v["version"]) == str(run["prompt_version"])
                ),
                None,
            )
        except Exception as exc:
            self.logger.warning(
                "run_prompt_unavailable", extra={"run_id": run.get("run_id"), "error_type": type(exc).__name__}
            )
            return None

    def _mkt(self) -> str:
        from ..platform.runtime import platform_names

        names = platform_names(self.profile)
        return f"{names.catalog}.{names.marketplace}"

    def _dashboard_rows(
        self,
        days: int | None,
        start: str | None,
        end: str | None,
        filters: dict[str, list[str]] | None,
        org_id: str | None = None,
    ) -> tuple[list[dict], int | None]:
        """The window's call-grain rows (one cached 90-day window, cut in Python) and the days used."""
        from datetime import date, timedelta

        from . import usage_dashboard as ud

        try:
            start_d = date.fromisoformat(start) if start else None
            end_d = date.fromisoformat(end) if end else None
        except ValueError as exc:
            raise ValueError("start/end must be YYYY-MM-DD") from exc
        days = None if (start_d or end_d) else max(1, min(int(days or 7), 90))
        for values in (filters or {}).values():
            for value in values:
                _safe_value(value)
        view = f"{self._obs()}.v_model_call_cost"
        dialect = self.queries.dialect
        org_clause = self.queries.org_events(org_id) if org_id else None
        if start_d and start_d < date.today() - timedelta(days=ud.CACHED_DAYS):
            rows = self._query(
                ud.calls_sql(view, None, start_d, end_d, dialect, org_clause), ttl=60
            )  # older than the cache
        else:  # one cached 90-day window; the time window is cut in Python (no warehouse round trip)
            rows = ud.in_window(
                self._query_swr(ud.calls_sql(view, ud.CACHED_DAYS, dialect=dialect, org_clause=org_clause), ttl=60),
                days,
                start_d,
                end_d,
            )
        return rows, days

    def dashboard_calls(
        self,
        days: int | None = 7,
        start: str | None = None,
        end: str | None = None,
        filters: dict[str, list[str]] | None = None,
        limit: int = 10,
        offset: int = 0,
        org_id: str | None = None,
    ) -> dict:
        """One page of the drill-down's individual calls, filtered before paging (R14)."""
        from . import usage_dashboard as ud

        rows, _ = self._dashboard_rows(days, start, end, filters, org_id)
        return ud.calls_page(ud.apply_filters(rows, filters or {}), limit, offset)

    def dashboard(
        self,
        page: str = "overview",
        days: int | None = 7,
        start: str | None = None,
        end: str | None = None,
        filters: dict[str, list[str]] | None = None,
        org_id: str | None = None,
    ) -> dict:
        """The Lakeview dashboard's pages over v_model_call_cost (api/usage_dashboard.py)."""
        from . import usage_dashboard as ud

        if page not in ("overview", "drilldown"):
            raise ValueError("page must be overview or drilldown")
        rows, days = self._dashboard_rows(days, start, end, filters, org_id)
        body = ud.build(rows, filters or {}, page)
        body["org_id"] = org_id
        if page == "overview":
            try:
                body["chargeback"] = self.chargeback(90, org_id)
            except Exception as exc:  # before revision 0010 (no org columns): page still loads
                body["chargeback"] = []
                self.logger.warning("chargeback_unavailable", extra={"error_type": type(exc).__name__})
            try:
                body["rate_card"] = self._query_swr(self.queries.rate_card(), ttl=300)
            except Exception as exc:  # the rate card is context, not the page
                body["rate_card"] = []
                self.logger.warning("rate_card_unavailable", extra={"error_type": type(exc).__name__})
        return {
            **body,
            "window": {"days": days, "start": start, "end": end},
            "dashboard_url": self.settings.dashboard_url,
        }

    # ------------------------------------------------------------ live settings (notebook 06)
    def refresh_config(self, force: bool = False, background: bool = False) -> None:
        """Re-read <mkt>.app_config (at most once per TTL, only when requests arrive) and apply
        changes: a new store/cache, or a rebuilt copilot. Never fails a request. background=True
        (chat, models) does not make the request wait for the warehouse query."""
        if (
            not force
            and self._config_read_at is not None
            and time.monotonic() - self._config_read_at < self._config_ttl
        ):
            return
        self._config_read_at = time.monotonic()
        if background:
            threading.Thread(target=self._read_config, name="app-config", daemon=True).start()
            return
        self._read_config()

    def _read_config(self) -> None:
        try:
            from ..platform.app_config import merge_rows, read_sql
            from ..platform.runtime import platform_names

            rows = (self._query_fn or self._warehouse)(
                read_sql(platform_names(self.profile), self.settings.app_name, self.queries.dialect)
            )
            models = {m["key"] for m in self.models(apply=False)}
            wanted = merge_rows(self.config, rows, models)
        except Exception as exc:  # table missing, warehouse asleep...: keep current
            self.config_status = f"kept current settings ({type(exc).__name__})"
            return
        self.config_status = f"read {len(rows)} stored settings"
        if wanted != self.config:
            self.apply_config(wanted)

    def apply_config(self, wanted) -> None:
        with self._lock:  # never switch in the middle of a turn
            old, self.config = self.config, wanted
            if wanted.session_store != old.session_store and self._store_factory:
                store, cache, effective = self._store_factory(wanted.session_store)
                self.store, self.cache = store, cache
                from dataclasses import replace

                self.settings = replace(self.settings, session_store=effective)
            self._forget_agents()
        self.logger.info("app_config_applied", extra={"config": wanted.as_dict(), "previous": old.as_dict()})

    # ------------------------------------------------------------ setup doctor (Doctor page)
    def doctor_state(self, requester) -> dict:
        """The newest doctor run this person may see (Q5: runs are ``platform.doctor`` jobs), or "not run yet".
        Nothing is checked here. ``job`` is the newest run, also while it is queued or running, so the page can follow
        it; its findings come from the newest run that finished with a result this person may read."""
        unavailable = self._doctor_unavailable()
        if unavailable:
            return unavailable
        from ..jobs import JobStatus

        page = self.job_service.list(requester, kind="platform.doctor", limit=10)
        if not page.items:
            return {"available": True, "ran": False}
        newest = page.items[0]
        done = next((j for j in page.items if j.status is JobStatus.SUCCEEDED and j.result is not None), None)
        body = dict(done.result) if done else {"available": True, "ran": False}
        return {**body, "job": {**newest.as_dict(), "label": self.job_service.label(newest.kind)}}

    def run_doctor(self, requester) -> tuple[int, dict]:
        """Start the read-only setup doctor as a job (``platform.doctor``, Q5): ``202`` with the job, which the page
        follows; ``200`` with the reason where the doctor cannot run here."""
        unavailable = self._doctor_unavailable()
        if unavailable:
            return 200, unavailable
        job = self.enqueue_operation(requester, "platform.doctor").job
        return 202, {"job_id": job.job_id, "status": job.status.value, "label": self.job_service.label(job.kind)}

    def _doctor_unavailable(self) -> dict | None:
        if self.profile.platform is None or self.profile.environment != "databricks":
            from .platform_view import doctor_unavailable

            return doctor_unavailable(
                "This environment is not a Databricks workspace. The doctor checks the "
                "workspace you deploy to: run the app against it, or use "
                "`lighthouse platform doctor` from a terminal."
            )
        return None

    # ------------------------------------------------------------ warm-up (before a demo)
    def warmup(self) -> dict:
        """Load the copilot and touch every backend once (cold calls take up to ~8 s; Genie and
        the SQL warehouse can take longer on first use). Calls are tracked (activity app)."""
        steps = {}

        def step(name, fn):
            started = time.perf_counter()
            try:
                detail = fn()
                steps[name] = {"status": "ok", "ms": round((time.perf_counter() - started) * 1000), "detail": detail}
            except Exception as exc:  # report, never fail the warm-up as a whole
                steps[name] = {
                    "status": "error",
                    "ms": round((time.perf_counter() - started) * 1000),
                    "detail": f"{type(exc).__name__}: {str(exc)[:160]}",
                }

        if self.settings.features.enabled("agents"):  # copilot, Genie and tools only when switched on
            with self._lock, tracked_run(self.profile, self.logger, "app", use_case_id=self.settings.use_case):
                step("copilot", lambda: sorted(getattr(self.copilot(), "tools", {})))
                tools = getattr(self._copilot, "tools", {}) if self._copilot is not None else {}
                if "get_claim_case" in tools:
                    step("claim_case", lambda: tools["get_claim_case"].run({"case_id": "CSET-STD-001"}).summary)
                if "search_guidance" in tools:
                    step(
                        "guidance",
                        lambda: tools["search_guidance"].run({"query": "employer statement last day worked"}).summary,
                    )
                if "ask_portfolio" in tools:
                    step(
                        "genie", lambda: tools["ask_portfolio"].run({"question": "How many claims are there?"}).summary
                    )
        step("warehouse", lambda: f"{len(self.usage_recent(5))} recent calls")
        step(
            "prompt_registry",
            lambda: [
                f"{p['short_name']}: {p.get('versions')} versions, published {p.get('published_version') or 'none'}"
                for p in self.registry_service.list_prompts()
            ],
        )

        def evals():  # a run's traces load as an eval.traces job when it finishes (Q6): nothing to warm here
            return f"{len(self.eval_runs(10))} runs"

        step("evaluations", evals)
        step("dashboard", lambda: f"{self.dashboard(days=7)['rows_in_window']} calls in 7 days")
        step("use_cases", lambda: f"{len(self.use_cases())} use cases, {len(self.datasets())} datasets")
        return {"steps": steps, "ready": all(s["status"] == "ok" for s in steps.values())}

    # ------------------------------------------------------------ semantic cache (guidance only)
    def cache_stats(self) -> dict:
        semantic = self.cache.stats() if self.cache is not None else {"backend": "off"}
        return {
            **semantic,
            "query_cache": self._cache_counters.snapshot(len(self._cache)),
        }  # reads of the warehouse (PF3)

    def cache_clear(self) -> dict:
        return {"cleared": self.cache.clear() if self.cache is not None else 0}

    # ------------------------------------------------------------ health
    def shell(self) -> dict:
        """What the UI shell needs besides the person (``/api/bootstrap``, PF4): from memory only."""
        return {"profile": self.profile.name, "features": self.settings.features.as_dict()}

    def liveness(self) -> dict:
        """``/api/health`` (PF4): the process answers. No configuration refresh, no credentials, no database."""
        return {"status": "ok", **self.shell()}

    def health(self) -> dict:
        """``/api/health/deep``: everything the status line, Home's platform signals and the runbooks check."""
        checks = {
            "profile": self.profile.name,
            "session_store": self.store.describe(),
            "store_setting": self.settings.session_store,
            "use_case": self.settings.use_case,
        }
        from ..sessions.status import store_report

        checks["conversation_store"] = store_report(
            self.settings.session_store, self.store, self.cache
        )  # PF7: never a silent fallback
        try:
            from ..gateway import build_auth

            build_auth(self.profile.gateway.auth).headers()
            checks["workspace_auth"] = "ok"
        except Exception as exc:
            checks["workspace_auth"] = f"error: {type(exc).__name__}"
        checks["copilot"] = "ready" if self._copilot is not None else "not loaded (loads on first chat)"
        checks["semantic_cache"] = (
            self.cache.describe() if self.cache is not None and self.config.semantic_cache == "on" else "off"
        )
        checks["live_settings"] = {
            **self.config.as_dict(),
            "app_name": self.settings.app_name,
            "status": self.config_status,
        }
        checks["features"] = self.settings.features.as_dict()  # the UI hides what is off (ADR-027)
        if self.settings.features.enabled("lakebase"):
            from ..sessions.status import lakebase_status

            checks["lakebase"] = lakebase_status(self.store, self.settings.session_store, self.logger)
        checks["job_queue"] = self._queue_report()
        return checks

    def _queue_report(self) -> dict:
        """Which queue background jobs go through (X-107). Memory is said out loud: its jobs end with the process."""
        from ..jobs import PgQueuerJobQueue

        setting = self.profile.ops_store.kind
        try:
            queue = self.job_service.queue
        except Exception as exc:  # said, never hidden: nothing can be queued
            self.logger.warning("job_queue_unavailable", extra={"error_type": type(exc).__name__})
            return {"setting": setting, "in_use": None, "error": type(exc).__name__}
        lasting = isinstance(queue, PgQueuerJobQueue)
        return {
            "setting": setting,
            "in_use": "pgqueuer" if lasting else "memory",
            "survives_restart": lasting,
            "worker": self.profile.worker.mode,
        }


def _safe_value(value: str) -> str:
    """Filter values (model keys, use cases, activities...): never reach SQL, but keep them
    to the identifier alphabet anyway."""
    cleaned = "".join(ch for ch in str(value) if ch.isalnum() or ch in "_-.:/ ")
    if cleaned != str(value) or len(cleaned) > 200:
        raise ValueError("invalid filter value")
    return cleaned


def _safe(value: str) -> str:
    """Identifier-ish values only in SQL literals (use case, run ID)."""
    cleaned = "".join(ch for ch in str(value) if ch.isalnum() or ch in "_-.")
    if cleaned != str(value):
        raise ValueError("invalid identifier")
    return cleaned
