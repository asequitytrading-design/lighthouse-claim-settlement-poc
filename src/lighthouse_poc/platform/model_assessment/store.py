"""The assessments in the platform tables (MM10): rows, results, and the state a grant is checked against.

No answer text is ever written here: a result holds a number or a short fact, the parameter version and limit that were in
force, a count of cases, an evaluation run ID and a reason in words that quote nothing from an answer.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Mapping

from .grant import AssessmentState

ASSESSMENT = "model_assessment"
RESULT = "model_assessment_result"
STATUSES = ("queued", "running", "completed", "failed", "cancelled")
OPEN = ("queued", "running")
COLUMNS = (
    "assessment_id register_id model_key compare_key judge_key datasets job_id grant_hash status calls_planned "
    "estimated_cost started_by started_by_name org_id created_at finished_at"
).split()
RESULT_COLUMNS = (
    "assessment_id model_key parameter_key parameter_version direction limit_value requirement value state cases run_id "
    "reason source entered_by entered_at"
).split()


@dataclass(frozen=True)
class NewAssessment:
    assessment_id: str
    register_id: str
    model_key: str
    compare_key: str | None
    judge_key: str | None
    datasets: str  # JSON: the golden sets with their versions
    grant_hash: str
    calls_planned: int
    estimated_cost: float | None
    started_by: str
    started_by_name: str | None
    org_id: str | None


class AssessmentStore:
    def __init__(
        self,
        query: Callable[[str], list[dict]],
        execute: Callable[[str], None],
        table: Callable[[str], str],
        dialect: Any,
    ):
        self._query, self._execute, self._table, self._q = query, execute, table, dialect.literal

    # ------------------------------------------------------------ writes
    def create(self, new: NewAssessment, at: datetime | None = None) -> None:
        q = self._q
        row = {
            **new.__dict__,
            "job_id": None,
            "status": "queued",
            "created_at": at or datetime.now(timezone.utc),
            "finished_at": None,
        }
        cells = ", ".join("NULL" if row[c] is None else q(row[c]) for c in COLUMNS)
        self._execute(f"INSERT INTO {self._table(ASSESSMENT)} ({', '.join(COLUMNS)}) VALUES ({cells})")

    def set_job(self, assessment_id: str, job_id: str) -> None:
        q = self._q
        self._execute(
            f"UPDATE {self._table(ASSESSMENT)} SET job_id = {q(job_id)} WHERE assessment_id = {q(assessment_id)}"
        )

    def move(self, assessment_id: str, status: str, *, only_from: tuple[str, ...] = OPEN) -> None:
        """Change the status; an assessment that has ended stays as it ended (``only_from``)."""
        q = self._q
        ended = "" if status in OPEN else f", finished_at = {q(datetime.now(timezone.utc))}"
        allowed = ", ".join(q(s) for s in only_from)
        self._execute(
            f"UPDATE {self._table(ASSESSMENT)} SET status = {q(status)}{ended} "
            f"WHERE assessment_id = {q(assessment_id)} AND status IN ({allowed})"
        )

    def put_results(self, assessment_id: str, rows: list[Mapping[str, Any]]) -> None:
        """Replace the results of the assessment (a job picked again after a lost worker writes the same rows again)."""
        q, table = self._q, self._table(RESULT)
        # what a person entered stays; only what the job measured (or left open for a person) is written again
        self._execute(f"DELETE FROM {table} WHERE assessment_id = {q(assessment_id)} AND entered_by IS NULL")
        for row in rows:
            full = {"assessment_id": assessment_id, **row}
            cells = ", ".join("NULL" if full.get(c) is None else q(full[c]) for c in RESULT_COLUMNS)
            self._execute(f"INSERT INTO {table} ({', '.join(RESULT_COLUMNS)}) VALUES ({cells})")

    def put_fact(self, assessment_id: str, model_key: str, parameter_key: str, row: Mapping[str, Any]) -> None:
        q, table = self._q, self._table(RESULT)
        self._execute(
            f"DELETE FROM {table} WHERE assessment_id = {q(assessment_id)} AND model_key = {q(model_key)} "
            f"AND parameter_key = {q(parameter_key)}"
        )
        full = {"assessment_id": assessment_id, "model_key": model_key, "parameter_key": parameter_key, **row}
        cells = ", ".join("NULL" if full.get(c) is None else q(full[c]) for c in RESULT_COLUMNS)
        self._execute(f"INSERT INTO {table} ({', '.join(RESULT_COLUMNS)}) VALUES ({cells})")

    # ------------------------------------------------------------ reads
    def state(self, assessment_id: str) -> AssessmentState | None:
        """What a grant is checked against; read now, never cached: a grant must end the moment the assessment does."""
        rows = self._query(
            "SELECT status, grant_hash, model_key, compare_key, started_by "
            f"FROM {self._table(ASSESSMENT)} WHERE assessment_id = {self._q(assessment_id)}"
        )
        if not rows:
            return None
        r = rows[0]
        models = tuple(m for m in (r.get("model_key"), r.get("compare_key")) if m)
        return AssessmentState(str(r["status"]), str(r.get("grant_hash") or ""), models, str(r["started_by"]))

    def get(self, assessment_id: str) -> dict | None:
        rows = self._query(
            f"SELECT {self._visible()} FROM {self._table(ASSESSMENT)} WHERE assessment_id = {self._q(assessment_id)}"
        )
        return _shown(rows[0]) if rows else None

    def listed(self, *, org_id: str | None = None, register_id: str | None = None, limit: int = 50, offset: int = 0):
        where = [f"org_id = {self._q(org_id)}"] if org_id else []
        if register_id:
            where.append(f"register_id = {self._q(register_id)}")
        clause = f" WHERE {' AND '.join(where)}" if where else ""
        total = self._query(f"SELECT COUNT(*) AS n FROM {self._table(ASSESSMENT)}{clause}")[0]["n"]
        rows = self._query(
            f"SELECT {self._visible()} FROM {self._table(ASSESSMENT)}{clause} "
            f"ORDER BY created_at DESC LIMIT {int(limit)} OFFSET {int(offset)}"
        )
        return [_shown(r) for r in rows], int(total)

    def results(self, assessment_id: str) -> list[dict]:
        rows = self._query(
            f"SELECT {', '.join(RESULT_COLUMNS[1:])} FROM {self._table(RESULT)} "
            f"WHERE assessment_id = {self._q(assessment_id)}"
        )
        return [dict(r) for r in rows]

    def _visible(self) -> str:
        return ", ".join(c for c in COLUMNS if c != "grant_hash")  # the hash never leaves the store


def _shown(row: Mapping[str, Any]) -> dict:
    out = dict(row)
    for key in ("created_at", "finished_at"):
        out[key] = str(out[key]) if out.get(key) else None
    return out


def store_for(profile: Any, logger: Any) -> AssessmentStore:
    """The store of a profile with platform tables, for the worker and the CLI (the API uses its own services)."""
    from ..dialect import dialect_for
    from ..runtime import platform_names, platform_sql

    query, execute = platform_sql(profile, logger)
    return AssessmentStore(query, execute, platform_names(profile).table, dialect_for(profile))


def adopt_grant(profile: Any, logger: Any, principal_id: str | None) -> bool:
    """For ``lighthouse eval`` started by an assessment's job: hold the grant it passed in its environment, if any."""
    import os

    from .grant import ENV, adopt_from_environment

    if not os.environ.get(ENV) or getattr(profile, "platform", None) is None:
        return False
    return adopt_from_environment(store_for(profile, logger).state, principal_id)
