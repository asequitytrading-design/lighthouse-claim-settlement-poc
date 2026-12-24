"""Usage, evaluation runs and the dashboard (X-119, moved from ``services``)."""

from __future__ import annotations
from .part import Part
from .safe import _safe, _safe_value


class DashboardService(Part):
    def usage_summary(self, hours: int = 24, use_case: str | None = None, org_id: str | None = None) -> dict:
        hours = max(1, min(int(hours), 24 * 90))
        use_case = _safe(use_case) if use_case else None
        q = self.app.queries
        by_model = self.app.sql.query(q.usage_by_model(hours, use_case, org_id))
        by_activity = self.app.sql.query(q.usage_by_activity(hours, use_case, org_id))
        timeline = self.app.sql.query(q.usage_timeline(hours, use_case, org_id))
        return {
            "hours": hours,
            "by_model": by_model,
            "by_activity": by_activity,
            "timeline": timeline,
            "dashboard_url": self.app.settings.dashboard_url,
        }

    def usage_recent(self, limit: int = 50, org_id: str | None = None) -> list[dict]:
        return self.app.sql.query(self.app.queries.usage_recent(limit, org_id), ttl=15)

    def chargeback(self, days: int = 90, org_id: str | None = None) -> list[dict]:
        """Calls, tokens and cost per organization and month (AC9)."""
        return self.app.sql.query_swr(self.app.queries.org_chargeback(days, org_id), ttl=300)

    def eval_runs(self, limit: int = 50) -> list[dict]:
        return self.app.evaluations.runs(limit)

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
        page = self.app.evaluations.runs_page(filters, limit, offset)
        try:
            page["facets"] = self.app.evaluations.run_facets()
        except Exception as exc:  # filters are a convenience; the page still renders
            self.logger.warning("run_facets_unavailable", extra={"error_type": type(exc).__name__})
            page["facets"] = {"prompt": [], "version": [], "model": [], "verdict": []}
        return page

    def eval_run(self, run_id: str) -> dict:
        from ..guidance import run_findings

        found = self.app.evaluations.run(run_id)
        if found:
            run = found["run"]
            run["dataset_version_label"] = self.app.catalog.dataset_version_label(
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
                    for v in self.app.registry_service.versions(run["prompt_name"])
                    if str(v["version"]) == str(run["prompt_version"])
                ),
                None,
            )
        except Exception as exc:
            self.logger.warning(
                "run_prompt_unavailable", extra={"run_id": run.get("run_id"), "error_type": type(exc).__name__}
            )
            return None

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
        view = f"{self.app._obs()}.v_model_call_cost"
        dialect = self.app.queries.dialect
        org_clause = self.app.queries.org_events(org_id) if org_id else None
        if start_d and start_d < date.today() - timedelta(days=ud.CACHED_DAYS):
            rows = self.app.sql.query(
                ud.calls_sql(view, None, start_d, end_d, dialect, org_clause), ttl=60
            )  # older than the cache
        else:  # one cached 90-day window; the time window is cut in Python (no warehouse round trip)
            rows = ud.in_window(
                self.app.sql.query_swr(
                    ud.calls_sql(view, ud.CACHED_DAYS, dialect=dialect, org_clause=org_clause), ttl=60
                ),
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
                body["rate_card"] = self.app.sql.query_swr(self.app.queries.rate_card(), ttl=300)
            except Exception as exc:  # the rate card is context, not the page
                body["rate_card"] = []
                self.logger.warning("rate_card_unavailable", extra={"error_type": type(exc).__name__})
        return {
            **body,
            "window": {"days": days, "start": start, "end": end},
            "dashboard_url": self.app.settings.dashboard_url,
        }
