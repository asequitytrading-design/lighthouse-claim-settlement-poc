"""The upgrades in the platform tables (MM3): rows, items, and the one-open-upgrade rule (MM-D3)."""

from __future__ import annotations

import json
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
            # a write that races another is refused by the database (Delta: DELTA_CONCURRENT_APPEND, seen on a real
            # workspace; Postgres: the unique index of open upgrades): the other start won, and this one is the same
            # answer as when it saw the open upgrade
            other = self.open_of_model(upgrade.org_id, upgrade.model_key)
            if other is not None and other.upgrade_id != upgrade.upgrade_id:
                return False
            raise
        rows = self._query(f"SELECT upgrade_id FROM {table} WHERE upgrade_id = {q(upgrade.upgrade_id)}")
        if not rows:
            return False
        if items:  # one statement, so an upgrade has all its prompts or none
            lines = ", ".join(f"({self._cells(ITEM_COLUMNS, {**item.__dict__, 'agents': None})})" for item in items)
            try:
                self._execute(f"INSERT INTO {self._table(ITEM)} ({', '.join(ITEM_COLUMNS)}) VALUES {lines}")
            except Exception:
                self.close(
                    upgrade.upgrade_id, CANCELLED, upgrade.started_by
                )  # no upgrade without its prompts is left open
                raise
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

    def set_runs(
        self,
        upgrade_id: str,
        prompt_name: str,
        *,
        baseline: tuple[str, str] | None = None,
        candidate: tuple[str, str] | None = None,
    ) -> None:
        """Run IDs of finished jobs, each given as (job ID, run ID). A run is written only where the item still has that
        job and no run yet, so a read that began before *evaluate again* cannot put an earlier run on the new pin."""
        q = self._q
        for side, given in (("baseline", baseline), ("candidate", candidate)):
            if given:
                job_id, run_id = given
                self._execute(
                    f"UPDATE {self._table(ITEM)} SET {side}_run_id = {q(run_id)} "
                    f"WHERE upgrade_id = {q(upgrade_id)} AND prompt_name = {q(prompt_name)} "
                    f"AND {side}_job_id = {q(job_id)} AND {side}_run_id IS NULL"
                )

    def set_decision(
        self,
        upgrade_id: str,
        prompt_name: str,
        decision: str,
        by: str,
        rationale: str,
        self_approved: bool,
        at: datetime | None = None,
        expect_candidate_job: str | None = None,
    ) -> None:
        """The decision on the item (MM-D5: never on the prompt version). Only an item that is not switched and, when
        given, still has the candidate evaluation whose evidence was checked: an evaluation again in between pinned it
        anew and its decision is not this one's. The caller reads the item back to see whether it was written."""
        q = self._q
        self._execute(
            f"UPDATE {self._table(ITEM)} SET decision = {q(decision)}, decided_by = {q(by)}, "
            f"decided_at = {q(at or datetime.now(timezone.utc))}, rationale = {q(rationale)}, "
            f"self_approved = {q(self_approved)} WHERE upgrade_id = {q(upgrade_id)} AND prompt_name = {q(prompt_name)} "
            "AND switched_at IS NULL"
            + (f" AND candidate_job_id = {q(expect_candidate_job)}" if expect_candidate_job else "")
        )

    def switched(self, upgrade_id: str, prompt_name: str, agents: list[dict], by: str, at: datetime) -> str:
        """The statement that records a switch (with the agents' previous models); it changes nothing twice."""
        q = self._q
        return (
            f"UPDATE {self._table(ITEM)} SET switched_at = {q(at)}, switched_by = {q(by)}, agents = {q(json.dumps(agents))} "
            f"WHERE upgrade_id = {q(upgrade_id)} AND prompt_name = {q(prompt_name)} AND switched_at IS NULL"
        )

    def rolled_back(self, upgrade_id: str, prompt_name: str, by: str, at: datetime) -> str:
        q = self._q
        return (
            f"UPDATE {self._table(ITEM)} SET rolled_back_at = {q(at)}, rolled_back_by = {q(by)} "
            f"WHERE upgrade_id = {q(upgrade_id)} AND prompt_name = {q(prompt_name)} AND switched_at IS NOT NULL "
            "AND rolled_back_at IS NULL"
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

    def items_of(self, upgrade_ids: list[str]) -> dict[str, list[Item]]:
        """The items of several upgrades in one statement (the list asks for a page at once)."""
        if not upgrade_ids:
            return {}
        ids = ", ".join(self._q(i) for i in upgrade_ids)
        rows = self._query(
            f"SELECT {', '.join(ITEM_COLUMNS)} FROM {self._table(ITEM)} WHERE upgrade_id IN ({ids}) ORDER BY prompt_name"
        )
        found: dict[str, list[Item]] = {i: [] for i in upgrade_ids}
        for row in rows:
            found[row["upgrade_id"]].append(item_from_row(row))
        return found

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
