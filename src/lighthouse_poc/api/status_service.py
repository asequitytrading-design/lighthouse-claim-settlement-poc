"""Health, warm-up, the guidance cache and the Doctor (X-119, moved from ``services``)."""

from __future__ import annotations
import time
from ..platform.usage_recorder import tracked_run
from .part import Part


class StatusService(Part):
    # ------------------------------------------------------------ setup doctor (Doctor page)
    def doctor_state(self, requester) -> dict:
        """The newest doctor run this person may see (Q5: runs are ``platform.doctor`` jobs), or "not run yet".
        Nothing is checked here. ``job`` is the newest run, also while it is queued or running, so the page can follow
        it; its findings come from the newest run that finished with a result this person may read."""
        unavailable = self._doctor_unavailable()
        if unavailable:
            return unavailable
        from ..jobs import JobStatus

        page = self.app.job_service.list(requester, kind="platform.doctor", limit=10)
        if not page.items:
            return {"available": True, "ran": False}
        newest = page.items[0]
        done = next((j for j in page.items if j.status is JobStatus.SUCCEEDED and j.result is not None), None)
        body = dict(done.result) if done else {"available": True, "ran": False}
        return {**body, "job": {**newest.as_dict(), "label": self.app.job_service.label(newest.kind)}}

    def run_doctor(self, requester) -> tuple[int, dict]:
        """Start the read-only setup doctor as a job (``platform.doctor``, Q5): ``202`` with the job, which the page
        follows; ``200`` with the reason where the doctor cannot run here."""
        unavailable = self._doctor_unavailable()
        if unavailable:
            return 200, unavailable
        job = self.app.enqueue_operation(requester, "platform.doctor").job
        return 202, {"job_id": job.job_id, "status": job.status.value, "label": self.app.job_service.label(job.kind)}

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

        if self.app.settings.features.enabled("agents"):  # copilot, Genie and tools only when switched on
            with self.app._lock, tracked_run(self.profile, self.logger, "app", use_case_id=self.app.settings.use_case):
                step("copilot", lambda: sorted(getattr(self.app.chats.copilot(), "tools", {})))
                tools = getattr(self.app.chats._copilot, "tools", {}) if self.app.chats._copilot is not None else {}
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
        step("warehouse", lambda: f"{len(self.app.dashboards.usage_recent(5))} recent calls")
        step(
            "prompt_registry",
            lambda: [
                f"{p['short_name']}: {p.get('versions')} versions, published {p.get('published_version') or 'none'}"
                for p in self.app.registry_service.list_prompts()
            ],
        )

        def evals():  # a run's traces load as an eval.traces job when it finishes (Q6): nothing to warm here
            return f"{len(self.app.dashboards.eval_runs(10))} runs"

        step("evaluations", evals)
        step("dashboard", lambda: f"{self.app.dashboards.dashboard(days=7)['rows_in_window']} calls in 7 days")
        step(
            "use_cases",
            lambda: f"{len(self.app.catalog.use_cases())} use cases, {len(self.app.catalog.datasets())} datasets",
        )
        return {"steps": steps, "ready": all(s["status"] == "ok" for s in steps.values())}

    # ------------------------------------------------------------ semantic cache (guidance only)
    def cache_stats(self) -> dict:
        semantic = self.app.cache.stats() if self.app.cache is not None else {"backend": "off"}
        return {
            **semantic,
            "query_cache": self.app.sql.cache_stats(),
        }  # reads of the warehouse (PF3)

    def cache_clear(self) -> dict:
        return {"cleared": self.app.cache.clear() if self.app.cache is not None else 0}

    # ------------------------------------------------------------ health
    def shell(self) -> dict:
        """What the UI shell needs besides the person (``/api/bootstrap``, PF4): from memory only."""
        return {"profile": self.profile.name, "features": self.app.settings.features.as_dict()}

    def liveness(self) -> dict:
        """``/api/health`` (PF4): the process answers. No configuration refresh, no credentials, no database."""
        return {"status": "ok", **self.shell()}

    def health(self) -> dict:
        """``/api/health/deep``: everything the status line, Home's platform signals and the runbooks check."""
        checks = {
            "profile": self.profile.name,
            "session_store": self.app.store.describe(),
            "store_setting": self.app.settings.session_store,
            "use_case": self.app.settings.use_case,
        }
        from ..sessions.status import store_report

        checks["conversation_store"] = store_report(
            self.app.settings.session_store, self.app.store, self.app.cache
        )  # PF7: never a silent fallback
        try:
            from ..gateway import build_auth

            build_auth(self.profile.gateway.auth).headers()
            checks["workspace_auth"] = "ok"
        except Exception as exc:
            checks["workspace_auth"] = f"error: {type(exc).__name__}"
        checks["copilot"] = "ready" if self.app.chats._copilot is not None else "not loaded (loads on first chat)"
        checks["semantic_cache"] = (
            self.app.cache.describe()
            if self.app.cache is not None and self.app.config.semantic_cache == "on"
            else "off"
        )
        checks["live_settings"] = {
            **self.app.config.as_dict(),
            "app_name": self.app.settings.app_name,
            "status": self.app.config_status,
        }
        checks["features"] = self.app.settings.features.as_dict()  # the UI hides what is off (ADR-027)
        if self.app.settings.features.enabled("lakebase"):
            from ..sessions.status import lakebase_status

            checks["lakebase"] = lakebase_status(self.app.store, self.app.settings.session_store, self.logger)
        checks["job_queue"] = self._queue_report()
        return checks

    def _queue_report(self) -> dict:
        """Which queue background jobs go through (X-107). Memory is said out loud: its jobs end with the process."""
        from ..jobs import PgQueuerJobQueue

        setting = self.profile.ops_store.kind
        try:
            queue = self.app.job_service.queue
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
