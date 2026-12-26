"""Named platform queries (PlatformStore port, R13 step 3; docs/portability.md port 4).

The API and services ask for a query by name; the SQL lives here, written in ANSI SQL with the
vendor differences delegated to a :class:`~lighthouse_poc.platform.dialect.SqlDialect`. Moving to
another warehouse means a new dialect (and, where needed, an override of one method here), not
edits across ``api/``.

Values are validated or rendered through the dialect's literal; relations come from the profile's
platform names (repository-controlled).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping

from .dialect import DatabricksDialect, SqlDialect

RUN_COLUMNS = (
    "run_id, experiment_id, use_case_id, prompt_name, prompt_version, model_key, model_service, "
    "judge_model_key, dataset_name, dataset_version, eval_spec, scorer_version, cases, "
    "combined_score, verdict, git_commit, started_at, finished_at"
)
MAX_PAGE = 500
_SAFE = re.compile(r"^[A-Za-z0-9_.:@/ -]{1,200}$")


def _checked(value: str) -> str:
    """Filter values come from facet lists; refuse anything that is not an identifier-like value."""
    text = str(value)
    if not _SAFE.match(text):
        raise ValueError(f"invalid filter value {text[:40]!r}")
    return text


# every column of use_case: 0001, 0010 (org), 0012 (experiment and settings), 0021 (SCD2)
USE_CASE_COLUMNS = [
    "use_case_id",
    "name",
    "description",
    "owner",
    "risk_tier",
    "data_classification",
    "status",
    "created_at",
    "updated_at",
    "org_id",
    "owner_principal_id",
    "experiment_id",
    "managed",
    "label",
    "variables",
    "output_fields",
    "gate_settings",
    "is_active",
    "retired_at",
    "retired_by",
    "valid_from",
    "valid_to",
    "is_current",
]


@dataclass(frozen=True)
class RunFilters:
    """Evaluation runs table filters (applied before paging). ``prompt`` matches the full name or
    its last segment (the UI shows short names)."""

    prompt: tuple[str, ...] = ()
    version: tuple[str, ...] = ()
    model: tuple[str, ...] = ()
    verdict: tuple[str, ...] = ()

    @classmethod
    def of(
        cls,
        prompt: Iterable[str] = (),
        version: Iterable[str] = (),
        model: Iterable[str] = (),
        verdict: Iterable[str] = (),
    ) -> "RunFilters":
        clean = lambda values: tuple(_checked(v) for v in values if str(v).strip())
        return cls(clean(prompt), clean(version), clean(model), clean(verdict))

    def active(self) -> bool:
        return bool(self.prompt or self.version or self.model or self.verdict)


@dataclass
class PlatformQueries:
    """SQL for the platform tables, one method per question the app asks."""

    obs: str  # <catalog>.<prefix>ai_observability
    mkt: str  # <catalog>.<prefix>ai_marketplace
    dialect: SqlDialect = field(default_factory=DatabricksDialect)
    kn: str | None = None  # <catalog>.<prefix>ai_knowledge (the knowledge index, X-124)

    def _in(self, column: str, values: Iterable[str]) -> str:
        return f"{column} IN ({', '.join(self.dialect.string(v) for v in values)})"

    # ------------------------------------------------------------ evaluation runs
    def _run_where(self, filters: RunFilters) -> str:
        clauses = []
        if filters.prompt:
            names = " OR ".join(
                f"prompt_name = {self.dialect.string(p)} OR prompt_name LIKE {self.dialect.string('%.' + p)}"
                for p in filters.prompt
            )
            clauses.append(f"({names})")
        if filters.version:
            clauses.append(self._in("prompt_version", filters.version))  # STRING column
        if filters.model:
            clauses.append(self._in("model_key", filters.model))
        if filters.verdict:
            clauses.append(self._in("verdict", filters.verdict))
        return (" WHERE " + " AND ".join(clauses)) if clauses else ""

    def eval_runs_page(self, filters: RunFilters, limit: int, offset: int = 0) -> str:
        limit = max(1, min(int(limit), MAX_PAGE))
        offset = max(0, int(offset))
        return (
            f"SELECT {RUN_COLUMNS} FROM {self.obs}.eval_run{self._run_where(filters)} "
            f"ORDER BY finished_at DESC, run_id {self.dialect.page(limit, offset)}"
        )

    def eval_runs_count(self, filters: RunFilters) -> str:
        return f"SELECT count(*) AS total FROM {self.obs}.eval_run{self._run_where(filters)}"

    def eval_run_facets(self) -> str:
        """Distinct filter values over all runs (small: one row per combination)."""
        return f"SELECT DISTINCT prompt_name, prompt_version, model_key, verdict FROM {self.obs}.eval_run"

    def eval_runs_for_version(self, name: str, version: str | None, limit: int = 50) -> str:
        where = f"prompt_name = {self.dialect.string(name)}"
        if version:
            where += f" AND prompt_version = {self.dialect.string(version)}"
        return (
            f"SELECT run_id, experiment_id, prompt_version, model_key, judge_model_key, dataset_name, "
            f"dataset_version, cases, combined_score, verdict, scorer_version, finished_at "
            f"FROM {self.obs}.eval_run WHERE {where} ORDER BY finished_at DESC {self.dialect.page(limit)}"
        )

    def eval_run(self, run_id: str) -> str:
        return f"SELECT * FROM {self.obs}.eval_run WHERE run_id = {self.dialect.string(run_id)}"

    def eval_run_experiment(self, run_id: str) -> str:
        return f"SELECT experiment_id FROM {self.obs}.eval_run WHERE run_id = {self.dialect.string(run_id)}"

    def eval_case_results(self, run_id: str) -> str:
        return (
            f"SELECT case_id, criterion, kind, value, score, passed, trace_id FROM {self.obs}.eval_case_result "
            f"WHERE run_id = {self.dialect.string(run_id)} ORDER BY case_id, kind, criterion"
        )

    def latest_decisions(self, run_ids: Iterable[str]) -> str:
        ids = list(run_ids)
        return self.dialect.latest_per(
            "eval_run_id, decision, reviewer, decided_at, prompt_version",
            f"{self.mkt}.release_decision",
            "eval_run_id",
            "decided_at DESC",
            self._in("eval_run_id", ids),
        )

    def latest_run_per_prompt(self) -> str:
        return self.dialect.latest_per(
            "prompt_name, prompt_version, run_id, verdict, combined_score, cases, model_key, dataset_name, finished_at",
            f"{self.obs}.eval_run",
            "prompt_name",
            "finished_at DESC",
        )

    # ------------------------------------------------------------ usage (v_model_call_cost)
    # ------------------------------------------------------------ org attribution (ADR-028, AC9)
    def org_events(self, org_id: str) -> str:
        """Predicate on ``event_id``: the call belongs to ``org_id``. A call's org is recorded on
        model_invocation (app calls) and gateway_usage (request tag lh_org); calls recorded with no
        org (before revision 0010) belong to Platform Team."""
        from ..access.model import DEFAULT_ORG_ID

        org = self.dialect.string(_checked(org_id))
        tagged = (
            f"SELECT event_id FROM {self.obs}.model_invocation WHERE event_id IS NOT NULL AND {{cond}} "
            f"UNION SELECT event_id FROM {self.obs}.gateway_usage WHERE event_id IS NOT NULL AND {{cond}}"
        )
        if org_id == DEFAULT_ORG_ID:
            other = tagged.format(cond=f"org_id IS NOT NULL AND org_id <> {org}")
            return f"(event_id IS NULL OR event_id NOT IN ({other}))"
        return f"event_id IN ({tagged.format(cond=f'org_id = {org}')})"

    def org_chargeback(self, days: int, org_id: str | None = None) -> str:
        """Calls, tokens and cost per organization and month (chargeback, AC9)."""
        from ..access.model import DEFAULT_ORG_ID

        d = self.dialect
        orgs = (
            f"SELECT event_id, max(org_id) AS org_id FROM (SELECT event_id, org_id FROM {self.obs}.model_invocation "
            f"WHERE org_id IS NOT NULL UNION ALL SELECT event_id, org_id FROM {self.obs}.gateway_usage "
            f"WHERE org_id IS NOT NULL) t GROUP BY event_id"
        )
        where = d.since("c.event_time", max(1, min(int(days), 400)), "DAYS")
        if org_id:
            where += f" AND coalesce(o.org_id, {d.string(DEFAULT_ORG_ID)}) = {d.string(_checked(org_id))}"
        return (
            f"SELECT coalesce(o.org_id, {d.string(DEFAULT_ORG_ID)}) AS org_id, "
            f"date_trunc('MONTH', c.event_time) AS month, count(*) AS calls, "
            f"sum(c.total_tokens) AS total_tokens, {d.round('sum(c.total_cost_usd)', 6)} AS cost_usd, "
            f"sum(CASE WHEN c.price_source IS NULL THEN 1 ELSE 0 END) AS unpriced_calls "
            f"FROM {self.obs}.v_model_call_cost c LEFT JOIN ({orgs}) o ON o.event_id = c.event_id "
            f"WHERE {where} GROUP BY 1, 2 ORDER BY 2 DESC, 1"
        )

    def usage_by_model(self, hours: int, use_case: str | None = None, org_id: str | None = None) -> str:
        d = self.dialect
        return (
            f"SELECT model_key, count(*) AS calls, sum(is_error) AS errors, "
            f"{d.percentile('latency_ms', 0.5)} AS p50_ms, {d.percentile('latency_ms', 0.95)} AS p95_ms, "
            f"sum(input_tokens) AS input_tokens, sum(output_tokens) AS output_tokens, "
            f"{self.dialect.round('sum(total_cost_usd)', 6)} AS cost_usd FROM {self.obs}.v_model_call_cost "
            f"WHERE {self._usage_where(hours, use_case, org_id)} GROUP BY model_key ORDER BY calls DESC"
        )

    def usage_by_activity(self, hours: int, use_case: str | None = None, org_id: str | None = None) -> str:
        return (
            f"SELECT activity, purpose, count(*) AS calls, {self.dialect.round('sum(total_cost_usd)', 6)} AS cost_usd "
            f"FROM {self.obs}.v_model_call_cost WHERE {self._usage_where(hours, use_case, org_id)} "
            f"GROUP BY activity, purpose ORDER BY calls DESC"
        )

    def usage_timeline(self, hours: int, use_case: str | None = None, org_id: str | None = None) -> str:
        return (
            f"SELECT date_trunc('HOUR', event_time) AS hour, model_key, count(*) AS calls, "
            f"{self.dialect.round('sum(total_cost_usd)', 6)} AS cost_usd FROM {self.obs}.v_model_call_cost "
            f"WHERE {self._usage_where(hours, use_case, org_id)} GROUP BY 1, 2 ORDER BY 1"
        )

    def _usage_where(self, hours: int, use_case: str | None, org_id: str | None = None) -> str:
        where = self.dialect.since("event_time", int(hours), "HOURS")
        if use_case:
            where += f" AND use_case_id = {self.dialect.string(_checked(use_case))}"
        if org_id:
            where += f" AND {self.org_events(org_id)}"
        return where

    def usage_recent(self, limit: int, org_id: str | None = None) -> str:
        limit = max(1, min(int(limit), MAX_PAGE))
        where = f"WHERE {self.org_events(org_id)} " if org_id else ""
        return (
            f"SELECT event_time, activity, purpose, model_key, status, latency_ms, input_tokens, output_tokens, "
            f"{self.dialect.round('total_cost_usd', 6)} AS cost_usd, run_id, case_id FROM {self.obs}.v_model_call_cost "
            f"{where}ORDER BY event_time DESC {self.dialect.page(limit)}"
        )

    def rate_card(self) -> str:
        return (
            f"SELECT model_key, effective_from, effective_to, currency, input_usd_per_1m_tokens, "
            f"output_usd_per_1m_tokens, price_source FROM {self.mkt}.v_model_price ORDER BY model_key, effective_from"
        )

    # ------------------------------------------------------------ agent registry (revision 0009, ADR-026)
    def agents(self) -> str:
        return (
            f"SELECT agent_id, display_name, description, agent_type, use_case_id, owner_team, risk_tier, status, "
            f"current_version, is_default, runtime, interface, created_by, created_at, updated_at, org_id, "
            f"owner_principal_id, retired_at, retired_by FROM {self.mkt}.agent WHERE is_current = TRUE "
            f"ORDER BY agent_id"
        )  # SCD2 (revision 0019): the current version of each agent

    def agent_version_numbers(self, agent_id: str) -> str:
        """Every registered version of one agent (a new version must be higher than all of them)."""
        return (
            f"SELECT version FROM {self.mkt}.agent_version WHERE agent_id = {self.dialect.literal(agent_id)} "
            f"ORDER BY version"
        )

    def agent_versions(self) -> str:
        """The current version of every agent (older versions stay in the table as history)."""
        return (
            f"SELECT v.agent_id, v.version, v.prompt_name, v.prompt_alias, v.model_key, v.judge_model_key, "
            f"v.eval_spec, v.guardrails_json, v.status, v.release_decision_id, v.notes "
            f"FROM {self.mkt}.agent_version v JOIN {self.mkt}.agent a "
            f"ON a.agent_id = v.agent_id AND a.current_version = v.version"
        )

    def gateway_agent_usage(self, days: int = 7) -> str:
        """Calls of each agent that the gateway logged (agent_id from its key), and the prompt it last reported."""
        since = self.dialect.since("event_time", int(days), "DAYS")
        return (
            f"SELECT u.agent_id, u.calls, u.errors, u.last_call_at, p.prompt_name, p.prompt_version FROM "
            f"(SELECT agent_id, count(*) AS calls, sum(CASE WHEN status_code >= 400 THEN 1 ELSE 0 END) AS errors, "
            f"max(event_time) AS last_call_at FROM {self.obs}.gateway_usage "
            f"WHERE agent_id IS NOT NULL AND {since} GROUP BY agent_id) u LEFT JOIN "
            f"(SELECT agent_id, prompt_name, prompt_version, row_number() OVER (PARTITION BY agent_id "
            f"ORDER BY event_time DESC, gateway_request_id) AS newest FROM {self.obs}.gateway_usage "
            f"WHERE agent_id IS NOT NULL AND prompt_name IS NOT NULL AND {since}) p "
            f"ON p.agent_id = u.agent_id AND p.newest = 1"
        )

    def published_prompts(self) -> str:
        """The published prompt version of each agent (prompt_release, written on publish)."""
        return (
            f"SELECT agent_id, prompt_name, prompt_version FROM {self.mkt}.prompt_release "
            f"WHERE slot = 'current' AND is_active = TRUE AND is_current = TRUE"
        )

    def agent_tools(self) -> str:
        return (
            f"SELECT t.agent_id, t.version, t.tool_name, t.label, t.purpose, t.backend_kind, t.required_feature, "
            f"t.position FROM {self.mkt}.agent_tool t JOIN {self.mkt}.agent a "
            f"ON a.agent_id = t.agent_id AND a.current_version = t.version ORDER BY t.agent_id, t.position"
        )

    # ------------------------------------------------------------ use cases = experiments (revision 0012, ADR-030)
    def linked_use_cases(self) -> str:
        """Experiments that carry a label or belong to an organization as a managed use case."""
        return (
            f"SELECT use_case_id, name, label, experiment_id, managed, org_id, updated_at, "
            f"variables, output_fields, gate_settings "
            f"FROM {self.mkt}.use_case WHERE experiment_id IS NOT NULL AND is_current = TRUE ORDER BY use_case_id"
        )

    def use_case_ids(self) -> str:
        return f"SELECT DISTINCT use_case_id FROM {self.mkt}.use_case"  # every name ever taken

    def use_case_states(self) -> str:
        """status, retired_at, retired_by of every use case with a row (SCD2, revision 0021)."""
        return (
            f"SELECT use_case_id, status, is_active, retired_at, retired_by FROM {self.mkt}.use_case "
            f"WHERE is_current = TRUE"
        )

    def insert_row(self, table: str, row: Mapping[str, Any]) -> str:
        """One row into a marketplace table (``table`` and the columns come from code, never from input)."""
        return (
            f"INSERT INTO {self.mkt}.{table} ({', '.join(row)}) "
            f"VALUES ({', '.join(self.dialect.literal(v) for v in row.values())})"
        )

    def update_use_case(self, use_case_id: str, changes: Mapping[str, Any], only_if: str | None = None) -> list[str]:
        """A change to a use case as a new SCD2 version of its row (revision 0021, ADR-037): copy, then switch."""
        from .scd2 import Scd2Change, change_time

        at = changes.get("updated_at") or change_time()
        return Scd2Change(
            f"{self.mkt}.use_case", {"use_case_id": use_case_id}, USE_CASE_COLUMNS, self.dialect.literal
        ).statements({**changes, "updated_at": at}, at, only_if=only_if)

    # ------------------------------------------------------------ scorers (revision 0013, ADR-030)
    def scorers(self, org_id: str, use_case_id: str | None = None) -> str:
        """Scorers of a use case, or of the whole organization, with their newest version."""
        lit = self.dialect.literal
        latest = self.dialect.latest_per(
            "scorer_id, version, status, ai_drafted",
            f"{self.mkt}.scorer_version",
            "scorer_id",
            "version DESC",
            f"org_id = {lit(org_id)}",
        )
        approved = (
            f"SELECT scorer_id, MAX(version) AS version FROM {self.mkt}.scorer_version "
            f"WHERE org_id = {lit(org_id)} AND status = 'approved' GROUP BY scorer_id"
        )
        return (
            f"SELECT s.scorer_id, s.use_case_id, s.name, s.kind, s.owner_principal_id, s.created_at, "
            f"v.version AS latest_version, v.status AS latest_status, v.ai_drafted, a.version AS approved_version "
            f"FROM {self.mkt}.scorer s JOIN ({latest}) v ON v.scorer_id = s.scorer_id "
            f"LEFT JOIN ({approved}) a ON a.scorer_id = s.scorer_id "
            f"WHERE s.org_id = {lit(org_id)}"
            + (f" AND s.use_case_id = {lit(use_case_id)}" if use_case_id else "")
            + " ORDER BY s.name"
        )

    def latest_scorer_results(self, use_cases: Iterable[str]) -> str:
        """Pass rate of every criterion in the latest run that had it, per use case (``eval_run.eval_spec``)."""
        passed = "CASE WHEN c.passed THEN 1.0 WHEN NOT c.passed THEN 0.0 END"
        per_run = (
            f"(SELECT r.eval_spec AS use_case, c.kind, c.criterion, r.run_id, r.finished_at, COUNT(*) AS cases, "
            f"COALESCE(AVG({passed}), AVG(c.score)) AS pass_rate "
            f"FROM {self.obs}.eval_case_result c JOIN {self.obs}.eval_run r ON r.run_id = c.run_id "
            f"WHERE c.kind <> 'combined' AND {self._in('r.eval_spec', list(use_cases))} "
            f"GROUP BY r.eval_spec, c.kind, c.criterion, r.run_id, r.finished_at) per_run"
        )
        return self.dialect.latest_per(
            "use_case, kind, criterion, run_id, finished_at, cases, pass_rate",
            per_run,
            "use_case, kind, criterion",
            "finished_at DESC",
        )

    def scorer(self, scorer_id: str) -> str:
        return f"SELECT scorer_id, kind FROM {self.mkt}.scorer WHERE scorer_id = {self.dialect.literal(scorer_id)}"

    def scorers_of_use_case(self, use_case_id: str) -> str:
        return f"SELECT scorer_id FROM {self.mkt}.scorer WHERE use_case_id = {self.dialect.literal(use_case_id)}"

    def approved_scorers_of_use_case(self, use_case_id: str) -> str:
        """The newest approved version of each scorer."""
        return (
            f"SELECT s.org_id, s.name, s.kind, MAX(v.version) AS version FROM {self.mkt}.scorer s "
            f"JOIN {self.mkt}.scorer_version v ON v.scorer_id = s.scorer_id "
            f"WHERE s.use_case_id = {self.dialect.literal(use_case_id)} AND v.status = 'approved' "
            f"GROUP BY s.org_id, s.name, s.kind ORDER BY s.name"
        )

    def update_scorer_version(self, scorer_id: str, version: int, status: str, changes: Mapping[str, Any]) -> str:
        lit = self.dialect.literal
        sets = ", ".join(f"{column} = {lit(value)}" for column, value in changes.items())
        return (
            f"UPDATE {self.mkt}.scorer_version SET {sets} WHERE scorer_id = {lit(scorer_id)} "
            f"AND version = {int(version)} AND status = {lit(status)}"
        )

    def scorer_versions(self, scorer_id: str) -> str:
        return (
            f"SELECT scorer_id, version, status, storage_key, sha256, format_version, author_principal_id, "
            f"ai_drafted, change_note, created_at, check_status, check_summary, check_model, checked_at, decided_by, "
            f"decided_at, self_approved, decision_note, mlflow_scorer_name, mlflow_scorer_version "
            f"FROM {self.mkt}.scorer_version "
            f"WHERE scorer_id = {self.dialect.literal(scorer_id)} ORDER BY version DESC"
        )

    # ------------------------------------------------------------ evaluation configurations (revision 0015)
    def eval_config(self, config_id: str) -> str:
        return f"SELECT * FROM {self.mkt}.eval_config WHERE config_id = {self.dialect.literal(config_id)}"

    def eval_configs(self, org_id: str, use_case_id: str) -> str:
        lit = self.dialect.literal
        return (
            f"SELECT * FROM {self.mkt}.eval_config WHERE org_id = {lit(org_id)} AND use_case_id = {lit(use_case_id)} "
            f"AND archived_at IS NULL ORDER BY created_at DESC, config_id"
        )

    def eval_configs_of_prompt(self, prompt_name: str) -> str:
        """Configurations (not archived) of a prompt, in every organization: a version they pin is kept."""
        return (
            f"SELECT config_id, name, use_case_id, prompts FROM {self.mkt}.eval_config "
            f"WHERE prompt_name = {self.dialect.literal(prompt_name)} AND archived_at IS NULL ORDER BY name, config_id"
        )

    def eval_config_models(self) -> str:
        """The models of every configuration that is not archived, in every organization."""
        return f"SELECT config_id, models, judge_model FROM {self.mkt}.eval_config WHERE archived_at IS NULL"

    def eval_config_dependents(self) -> str:
        """Who a configuration that is not archived belongs to and which models it uses, in every organization (MM2).
        ``models`` is JSON, so the model is matched by the caller."""
        return (
            f"SELECT config_id, org_id, use_case_id, name, prompt_name, models, judge_model, created_by "
            f"FROM {self.mkt}.eval_config WHERE archived_at IS NULL ORDER BY org_id, use_case_id, name, config_id"
        )

    def model_releases(self, model_key: str) -> str:
        """The published prompt versions agents run now whose approval run used the model (prompt_release, MM2)."""
        return (
            f"SELECT agent_id, prompt_name, prompt_version FROM {self.mkt}.prompt_release "
            f"WHERE slot = 'current' AND is_active = TRUE AND is_current = TRUE "
            f"AND model_key = {self.dialect.literal(model_key)} ORDER BY prompt_name, agent_id"
        )

    def knowledge_index_uses(self, model_key: str) -> str:
        """How many chunks of the knowledge index were embedded with the model (X-124): while any are, knowledge search
        needs it. No index (embeddings skipped): none."""
        if self.kn is None:
            raise ValueError("no knowledge schema named for these queries")
        return (
            f"SELECT COUNT(*) AS chunks FROM {self.kn}.document_chunk "
            f"WHERE embedding_model_key = {self.dialect.literal(model_key)}"
        )

    def archive_eval_config(self, config_id: str, archived_by: str | None, at: Any) -> str:
        lit = self.dialect.literal
        return (
            f"UPDATE {self.mkt}.eval_config SET archived_at = {lit(at)}, archived_by = {lit(archived_by)} "
            f"WHERE config_id = {lit(config_id)} AND archived_at IS NULL"
        )

    def runs_of_configs(self, config_ids: Iterable[str]) -> str:
        return (
            f"SELECT config_id, run_id, prompt_version, model_key, cases, combined_score, verdict, finished_at "
            f"FROM {self.obs}.eval_run WHERE {self._in('config_id', list(config_ids))} "
            f"ORDER BY finished_at DESC, run_id {self.dialect.page(MAX_PAGE)}"
        )

    # ------------------------------------------------------------ datasets (change log)
    def dataset_saves(self, column: str, values: list[str]) -> str:
        """Started versions with how many of their records are there (``saved``), newest first per dataset."""
        if column not in ("dataset_name", "use_case_id"):
            raise ValueError(column)
        wanted = ", ".join(self.dialect.literal(v) for v in values)
        return (
            f"SELECT c.dataset_name, c.use_case_id, c.dataset_version, c.content_digest, c.change_note, c.records_added, "
            f"c.records_updated, c.records_removed, c.record_count, c.changed_by, c.changed_at, s.saved "
            f"FROM {self.mkt}.eval_dataset_change c LEFT JOIN (SELECT dataset_name, dataset_version, COUNT(*) AS saved "
            f"FROM {self.mkt}.eval_dataset_snapshot GROUP BY dataset_name, dataset_version) s "
            f"ON s.dataset_name = c.dataset_name AND s.dataset_version = c.dataset_version "
            f"WHERE c.{column} IN ({wanted}) ORDER BY c.dataset_name, c.dataset_version DESC"
        )

    def datasets_of_use_case(self, use_case_id: str) -> str:
        return f"SELECT dataset_name FROM {self.mkt}.eval_dataset_change WHERE use_case_id = {self.dialect.literal(use_case_id)}"

    def prompts_of_use_case(self, use_case_id: str) -> str:
        """The use case's own prompt (same short name), when an organization owns it."""
        return (
            f"SELECT resource_name FROM {self.mkt}.org_resource WHERE resource_type = 'prompt' AND is_current = TRUE "
            f"AND (resource_name = {self.dialect.string(use_case_id)} "
            f"OR resource_name LIKE {self.dialect.string('%.' + use_case_id)})"
        )

    def dataset_version_for_digest(self, dataset: str, digest: str) -> str:
        return (
            f"SELECT dataset_version FROM {self.mkt}.eval_dataset_change "
            f"WHERE dataset_name = {self.dialect.string(dataset)} AND content_digest = {self.dialect.string(digest)} "
            f"ORDER BY dataset_version DESC {self.dialect.page(1)}"
        )


def queries_for(profile) -> PlatformQueries:
    """Named queries for a profile's platform names and dialect."""
    from .dialect import dialect_for
    from .runtime import platform_names

    names = platform_names(profile)
    return PlatformQueries(
        obs=f"{names.catalog}.{names.observability}",
        mkt=f"{names.catalog}.{names.marketplace}",
        dialect=dialect_for(profile),
        kn=f"{names.catalog}.{names.knowledge}",
    )
