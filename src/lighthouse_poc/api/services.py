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

import logging
import threading
import time
from typing import Any, Callable


from ..config import Profile, workspace_host
from ..platform.usage_recorder import FlushResult, UsageRecorder, tracked_run
from ..sessions.store import SessionStore
from .settings import AppSettings
from .warehouse import Warehouse
from .studio_service import StudioService
from .use_case_service import UseCaseService
from .playground_service import PlaygroundService
from .playground_service import _RUN_FIELDS
from .chat_service import ChatService

APP_ROLES = {"app"}
# how often a quiet chat turn's job is asked whether it is still there (X-83)
LISTED_STATUSES = {"approved", "candidate"}
TRACE_RUNS = 200  # the latest evaluation runs whose experiments are searched for traces, and whose traces are placed


class BackgroundRecorder(UsageRecorder):
    """Writes a turn's call events in a background thread, so the response is not held open
    by the SQL warehouse insert (a few seconds). Failures are logged by UsageRecorder."""

    def flush(self, records):
        if not records:
            return FlushResult("skipped", 0, "no calls recorded")
        threading.Thread(target=super().flush, args=(records,), name="usage-flush", daemon=True).start()
        return FlushResult("queued", 0, f"{len(records)} call events queued")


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
        self._model_factory = model_factory
        self.sql = Warehouse(profile, logger, query, execute)
        self.studio = StudioService(self)
        self.catalog = UseCaseService(self)
        self.playgrounds = PlaygroundService(self, cases)
        self.chats = ChatService(self, copilot_factory)
        self._lock = threading.Lock()  # one tracked turn at a time (see module doc)
        self._jobs_lock = threading.RLock()  # job_service and job_feed are built once (job_feed builds job_service)
        self.host = host or workspace_host(profile, required=False)
        self._registry_service, self._evaluations = registry_service, evaluations
        self._traces = None  # RecentTraces, built on first use (A6)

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
                lambda sql, ttl=60.0: self.sql.query(sql, ttl),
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

            self.chats.prepare_chat_turns()  # before the worker reads its kinds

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
        self.sql.invalidate(frozenset({"datasets"}), "job_done")
        forget = getattr(getattr(self.catalog, "_datasets_service", None), "forget", None)
        if forget is not None:
            forget((result or {}).get("name"))

    def _eval_job_done(self, job) -> None:
        """A run finished: drop cached eval queries and registry listings so it shows at once."""
        self.sql.invalidate(frozenset({"evaluations"}), "job_done")
        if self._registry_service is not None:
            self._registry_service.invalidate()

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
            self.chats._forget_agents()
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
    def platform_sql(self) -> tuple:
        """Uncached (query, execute) on the platform store (access control, ADR-028); see ``Warehouse``."""
        return self.sql.platform_sql()

    def access_sql(self) -> tuple:
        """The access store's (query, execute) (PF3); see ``Warehouse``."""
        return self.sql.access_sql()

    def _obs(self) -> str:
        from ..platform.runtime import platform_names

        names = platform_names(self.profile)
        return f"{names.catalog}.{names.observability}"

    def usage_summary(self, hours: int = 24, use_case: str | None = None, org_id: str | None = None) -> dict:
        hours = max(1, min(int(hours), 24 * 90))
        use_case = _safe(use_case) if use_case else None
        q = self.queries
        by_model = self.sql.query(q.usage_by_model(hours, use_case, org_id))
        by_activity = self.sql.query(q.usage_by_activity(hours, use_case, org_id))
        timeline = self.sql.query(q.usage_timeline(hours, use_case, org_id))
        return {
            "hours": hours,
            "by_model": by_model,
            "by_activity": by_activity,
            "timeline": timeline,
            "dashboard_url": self.settings.dashboard_url,
        }

    def usage_recent(self, limit: int = 50, org_id: str | None = None) -> list[dict]:
        return self.sql.query(self.queries.usage_recent(limit, org_id), ttl=15)

    def chargeback(self, days: int = 90, org_id: str | None = None) -> list[dict]:
        """Calls, tokens and cost per organization and month (AC9)."""
        return self.sql.query_swr(self.queries.org_chargeback(days, org_id), ttl=300)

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

            self._agent_registry = AgentRegistry(lambda sql: self.sql.query(sql, ttl=60), self.queries, self.logger)
        return self._agent_registry

    def fresh_agents(self) -> tuple[list, dict]:
        """The registry read now: before a change that depends on who uses something."""
        from ..platform.agent_registry import AgentRegistry

        return AgentRegistry(lambda sql: self.sql.read(sql), self.queries, self.logger).entries()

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
                return AgentRegistry(lambda sql: self.sql.read(sql), self.queries, self.logger).entries()[0]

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
                return self.sql.read(sql)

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
        """One change of several statements (agent create / edit / delete); see ``Warehouse.execute_all``."""
        self.sql.execute_all(statements, lambda: getattr(self.queries.dialect, "transactional_ddl", False))

    def agent_version_numbers(self, agent_id: str) -> list[int]:
        rows = self.sql.read(self.queries.agent_version_numbers(agent_id))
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
            run["dataset_version_label"] = self.catalog.dataset_version_label(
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
            rows = self.sql.query(
                ud.calls_sql(view, None, start_d, end_d, dialect, org_clause), ttl=60
            )  # older than the cache
        else:  # one cached 90-day window; the time window is cut in Python (no warehouse round trip)
            rows = ud.in_window(
                self.sql.query_swr(ud.calls_sql(view, ud.CACHED_DAYS, dialect=dialect, org_clause=org_clause), ttl=60),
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
                body["rate_card"] = self.sql.query_swr(self.queries.rate_card(), ttl=300)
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

            rows = self.sql.read(read_sql(platform_names(self.profile), self.settings.app_name, self.queries.dialect))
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
            self.chats._forget_agents()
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
                step("copilot", lambda: sorted(getattr(self.chats.copilot(), "tools", {})))
                tools = getattr(self.chats._copilot, "tools", {}) if self.chats._copilot is not None else {}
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
        step("use_cases", lambda: f"{len(self.catalog.use_cases())} use cases, {len(self.catalog.datasets())} datasets")
        return {"steps": steps, "ready": all(s["status"] == "ok" for s in steps.values())}

    # ------------------------------------------------------------ semantic cache (guidance only)
    def cache_stats(self) -> dict:
        semantic = self.cache.stats() if self.cache is not None else {"backend": "off"}
        return {
            **semantic,
            "query_cache": self.sql.cache_stats(),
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
        checks["copilot"] = "ready" if self.chats._copilot is not None else "not loaded (loads on first chat)"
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
