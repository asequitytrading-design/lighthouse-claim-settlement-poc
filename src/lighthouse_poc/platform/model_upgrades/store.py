"""The upgrades in the platform tables (MM3): rows, items, and the one-open-upgrade rule (MM-D3)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Callable

from .records import (
    CANCELLED,
    ITEM_COLUMNS,
    OPEN,
    UPGRADE_COLUMNS,
    Item,
    Pin,
    Upgrade,
    item_from_row,
    upgrade_from_row,
)

UPGRADE, ITEM = "model_upgrade", "model_upgrade_item"


class UpgradeStore:
    def __init__(
        self,
        query: Callable[[str], list[dict]],
        execute: Callable[[str], None],
        table: Callable[[str], str],
        dialect: Any,
    ):
        self._query, self._execute, self._table, self._q = query, execute, table, dialect.literal

    def _cells(self, columns: list[str], row: dict) -> str:
        return ", ".join("NULL" if row.get(c) is None else self._q(row[c]) for c in columns)

    # ------------------------------------------------------------ writes
    def create(self, upgrade: Upgrade, items: list[Item]) -> bool:
        """The upgrade and its items; False (nothing written) when the organization already has an open upgrade of the
        model, as one statement so two starts at once make one upgrade."""
        q, table = self._q, self._table(UPGRADE)
        values = self._cells(UPGRADE_COLUMNS, upgrade.__dict__)
        try:
            self._execute(
                f"INSERT INTO {table} ({', '.join(UPGRADE_COLUMNS)}) SELECT {values} "
                f"WHERE NOT EXISTS (SELECT 1 FROM {table} WHERE org_id = {q(upgrade.org_id)} "
                f"AND model_key = {q(upgrade.model_key)} AND status = {q(OPEN)})"
            )
        except Exception:
            # Delta refuses a write that races another on the same rows (DELTA_CONCURRENT_APPEND, seen on a real
            # workspace): the other start won, and this one is the same answer as when it saw the open upgrade
            other = self.open_of_model(upgrade.org_id, upgrade.model_key)
            if other is not None and other.upgrade_id != upgrade.upgrade_id:
                return False
            raise
        rows = self._query(f"SELECT upgrade_id FROM {table} WHERE upgrade_id = {q(upgrade.upgrade_id)}")
        if not rows:
            return False
        for item in items:
            row = {**item.__dict__, "agents": None}
            self._execute(
                f"INSERT INTO {self._table(ITEM)} ({', '.join(ITEM_COLUMNS)}) VALUES ({self._cells(ITEM_COLUMNS, row)})"
            )
        return True

    def repin(
        self, upgrade_id: str, prompt_name: str, pin: Pin, baseline_job: str | None, candidate_job: str | None
    ) -> None:
        """Evaluating an item again: the new pin and the two new jobs; both earlier runs and any decision are gone,
        because the evidence they rested on is replaced (MM3)."""
        q = self._q
        sets = {
            "prompt_version": pin.prompt_version,
            "use_case_id": pin.use_case_id,
            "dataset_name": pin.dataset_name,
            "dataset_version": pin.dataset_version,
            "scorer_version": pin.scorer_version,
            "judge_model_key": pin.judge_model_key,
            "baseline_job_id": baseline_job,
            "candidate_job_id": candidate_job,
            "baseline_run_id": None,
            "candidate_run_id": None,
            "decision": None,
            "decided_by": None,
            "decided_at": None,
            "rationale": None,
            "self_approved": None,
        }
        assign = ", ".join(f"{k} = {'NULL' if v is None else q(v)}" for k, v in sets.items())
        self._execute(
            f"UPDATE {self._table(ITEM)} SET {assign} WHERE upgrade_id = {q(upgrade_id)} AND prompt_name = {q(prompt_name)}"
        )

    def set_jobs(self, upgrade_id: str, prompt_name: str, baseline_job: str, candidate_job: str) -> None:
        q = self._q
        self._execute(
            f"UPDATE {self._table(ITEM)} SET baseline_job_id = {q(baseline_job)}, candidate_job_id = {q(candidate_job)} "
            f"WHERE upgrade_id = {q(upgrade_id)} AND prompt_name = {q(prompt_name)}"
        )

    def set_runs(self, upgrade_id: str, prompt_name: str, *, baseline: str | None, candidate: str | None) -> None:
        """Run IDs taken from finished jobs; written once, never over a run already kept."""
        q = self._q
        sets = [f"{c} = {q(v)}" for c, v in (("baseline_run_id", baseline), ("candidate_run_id", candidate)) if v]
        if sets:
            self._execute(
                f"UPDATE {self._table(ITEM)} SET {', '.join(sets)} "
                f"WHERE upgrade_id = {q(upgrade_id)} AND prompt_name = {q(prompt_name)}"
            )

    def close(self, upgrade_id: str, status: str, by: str, at: datetime | None = None) -> None:
        q = self._q
        self._execute(
            f"UPDATE {self._table(UPGRADE)} SET status = {q(status)}, closed_by = {q(by)}, "
            f"closed_at = {q(at or datetime.now(timezone.utc))} "
            f"WHERE upgrade_id = {q(upgrade_id)} AND status = {q(OPEN)}"
        )

    # ------------------------------------------------------------ reads (always of one organization)
    def get(self, org_id: str, upgrade_id: str) -> tuple[Upgrade, list[Item]] | None:
        """None for an upgrade of another organization, the same as for one that does not exist."""
        q = self._q
        rows = self._query(
            f"SELECT {', '.join(UPGRADE_COLUMNS)} FROM {self._table(UPGRADE)} "
            f"WHERE upgrade_id = {q(upgrade_id)} AND org_id = {q(org_id)}"
        )
        if not rows:
            return None
        items = self._query(
            f"SELECT {', '.join(ITEM_COLUMNS)} FROM {self._table(ITEM)} WHERE upgrade_id = {q(upgrade_id)} "
            "ORDER BY prompt_name"
        )
        return upgrade_from_row(rows[0]), [item_from_row(r) for r in items]

    def listed(
        self, org_id: str, status: str | None = None, limit: int = 10, offset: int = 0
    ) -> tuple[list[Upgrade], int]:
        q = self._q
        where = f"org_id = {q(org_id)}" + (f" AND status = {q(status)}" if status else "")
        total = self._query(f"SELECT COUNT(*) AS n FROM {self._table(UPGRADE)} WHERE {where}")[0]["n"]
        rows = self._query(
            f"SELECT {', '.join(UPGRADE_COLUMNS)} FROM {self._table(UPGRADE)} WHERE {where} "
            f"ORDER BY started_at DESC LIMIT {int(limit)} OFFSET {int(offset)}"
        )
        return [upgrade_from_row(r) for r in rows], int(total)

    def open_prompts(self, org_id: str) -> dict[str, str]:
        """Prompt name -> upgrade ID, for the prompts that are in an open upgrade of the organization."""
        q = self._q
        rows = self._query(
            f"SELECT i.prompt_name, i.upgrade_id FROM {self._table(ITEM)} i JOIN {self._table(UPGRADE)} u "
            f"ON u.upgrade_id = i.upgrade_id WHERE u.org_id = {q(org_id)} AND u.status = {q(OPEN)}"
        )
        return {r["prompt_name"]: r["upgrade_id"] for r in rows}

    def open_of_model(self, org_id: str, model_key: str) -> Upgrade | None:
        q = self._q
        rows = self._query(
            f"SELECT {', '.join(UPGRADE_COLUMNS)} FROM {self._table(UPGRADE)} WHERE org_id = {q(org_id)} "
            f"AND model_key = {q(model_key)} AND status = {q(OPEN)}"
        )
        return upgrade_from_row(rows[0]) if rows else None


__all__ = ["UpgradeStore", "CANCELLED"]
