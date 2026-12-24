"""Upgrades: one organization replaces a model, and every prompt is evaluated on both (MM3, ADR-055).

``ModelUpgrades`` holds the rules; what depends on the request (is this prompt the person's, which golden set does it use)
is decided by the API, which hands over a :class:`Pin` per prompt. Starting queues the two evaluations of every prompt
**all or none**; reading derives each item's state from its jobs and what is current now.
"""

from __future__ import annotations

import logging
import threading
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Any, Callable, Mapping, Protocol, Sequence

from ...impact import Impact, count
from .records import CANCELLED, DONE, OPEN, Item, Pin, Upgrade
from .rules import (
    UpgradeNotReady,
    MAX_PROMPTS,
    CatalogFacts,
    UpgradeClosed,
    UpgradeConflict,
    UpgradeInvalid,
    UpgradeNoRoom,
    UpgradeNotFound,
    item_state,
    replacement_problems,
    _run_of,
)
from .store import UpgradeStore

EVAL_RUN = "eval.run"


class Jobs(Protocol):
    """The part of the job service an upgrade uses."""

    def room(self, requester: Any, kind_name: str) -> tuple[int, int]: ...

    def start(self, requester: Any, payloads: list[dict]) -> list[tuple[str, bool]]:
        """One ``eval.run`` job per payload, all queued or none: (job ID, whether this call created it) in order. An identical
        evaluation that is already open is shared, not created again."""

    def states(self, job_ids: Sequence[str]) -> dict[str, Any]: ...

    def stop(self, job_id: str) -> None: ...


@dataclass(frozen=True)
class Now:
    """What is current for a prompt and its golden set. ``readable`` is False when the registry or the dataset could not be
    read: that is "cannot tell", never "no published version" or "the golden set changed"."""

    published: str | None = None
    digest: str | None = None
    cases: int | None = None
    readable: bool = True


@dataclass(frozen=True)
class Context:
    """What the service asks of the platform: injected, so a test puts fixed answers here."""

    catalog: Callable[[], CatalogFacts]
    has_notice: Callable[[str], bool]
    cutoff_on: Callable[[str], date | None]
    offered: Callable[[str], bool]  # the register's rule (MG-D3), by mode
    judge_key: Callable[[], str | None]
    judge_family: Callable[[], str | None]
    current: Callable[[str, str | None], Now]
    agents: Callable[[str, str | None], list[dict]]  # model key, use case -> agents that use it
    notice_now: Callable[[str], bool] | None = None  # has_notice read strictly (raises when unreadable): for a change


@dataclass(frozen=True)
class Allow:
    """What the person asking may do, beyond what the state allows: the API fills it from their permissions."""

    evaluate: bool = True
    decide: bool = True
    switch: bool = True
    rollback: bool = True


@dataclass(frozen=True)
class ItemView:
    """One item with its derived state and the runs it has now."""

    upgrade: Upgrade
    item: Item
    state: str
    baseline_run: str | None
    candidate_run: str | None
    readable: bool = True  # the published version and the golden set could be read: a change is made on facts only


class ModelUpgrades:
    def __init__(self, store: UpgradeStore, jobs: Jobs, context: Context, logger: logging.Logger):
        self._store, self._jobs, self._ctx, self.logger = store, jobs, context, logger
        self._starting = threading.Lock()  # a check for an open upgrade and the start that follows are one step
        # one decision, evaluation again, cancel, switch or rollback at a time: each reads the item first, then writes
        self.changing = threading.RLock()

    # ------------------------------------------------------------ the replacement, as it is now
    def replacement_problem(self, upgrade: Upgrade) -> str | None:
        """Why the replacement is not a fair one to move to now (MM-D9 again: retired, a notice of its own, not allowed by
        the register), or None. Read strictly: notices that cannot be read refuse the change instead of passing it."""
        ctx = self._ctx
        try:
            problems = replacement_problems(
                upgrade.model_key,
                upgrade.replacement_key,
                ctx.catalog(),
                ctx.notice_now or ctx.has_notice,
                ctx.offered,
                ctx.judge_family(),
            )
        except Exception as exc:
            raise UpgradeNotReady(
                "The model catalog or its notices could not be read, so nothing was changed. Try again."
            ) from exc
        return problems.get("replacement_key")

    # ------------------------------------------------------------ start
    def start(
        self,
        requester: Any,
        org_id: str,
        model_key: str,
        replacement_key: str,
        pins: Mapping[str, Pin],
        new_id: Callable[[], str] = lambda: uuid.uuid4().hex[:16],
    ) -> tuple[Upgrade, list[Item]]:
        """Check the models, the prompts and the room, queue both evaluations of every prompt (all or none), then record
        the upgrade. ``pins`` is what the API fixed for each prompt of the request."""
        ctx = self._ctx
        wanted = list(pins)
        if not wanted:
            raise UpgradeInvalid({"prompts": "Choose at least one prompt."})
        if len(wanted) > MAX_PROMPTS:
            raise UpgradeInvalid({"prompts": f"Choose at most {MAX_PROMPTS} prompts."})
        problems = replacement_problems(
            model_key, replacement_key, ctx.catalog(), ctx.has_notice, ctx.offered, ctx.judge_family()
        )
        if problems:
            raise UpgradeInvalid(problems)
        with self._starting:
            if self._store.open_of_model(org_id, model_key) is not None:
                raise UpgradeConflict(
                    f"This organization already has an open upgrade of {model_key}. Finish or cancel it first."
                )
            taken = self._store.open_prompts(org_id)
            clash = [p for p in wanted if p in taken]
            if clash:
                raise UpgradeInvalid(
                    {"prompts": "Already in an open upgrade: " + ", ".join(sorted(p.rsplit(".", 1)[-1] for p in clash))}
                )
            self._room(requester, len(wanted))
            payloads = [p for name in wanted for p in self._payloads(name, pins[name], model_key, replacement_key)]
            started = self._jobs.start(requester, payloads)  # all or none
            job_ids = [job_id for job_id, _ in started]
            created = [job_id for job_id, made in started if made]
            upgrade = Upgrade(
                new_id(),
                org_id,
                model_key,
                replacement_key,
                OPEN,
                requester.principal_id or "",
                datetime.now(timezone.utc),
            )
            items = [
                Item(
                    upgrade.upgrade_id,
                    name,
                    pins[name].prompt_version,
                    pins[name].use_case_id,
                    pins[name].dataset_name,
                    pins[name].dataset_version,
                    pins[name].scorer_version,
                    pins[name].judge_model_key,
                    baseline_job_id=job_ids[2 * i],
                    candidate_job_id=job_ids[2 * i + 1],
                )
                for i, name in enumerate(wanted)
            ]
            try:
                written = self._store.create(upgrade, items)
            except Exception:
                self._stop_all(
                    created
                )  # only what this start made: an evaluation of the person's own is not ours to stop
                raise
            if not written:  # another start got there first: nothing of ours may keep running
                self._stop_all(created)
                raise UpgradeConflict(
                    f"This organization already has an open upgrade of {model_key}. Finish or cancel it first."
                )
        self.logger.info(
            "model_upgrade_started",
            extra={
                "upgrade_id": upgrade.upgrade_id,
                "model_key": model_key,
                "replacement_key": replacement_key,
                "count": len(items),
                "kpi_name": "model_upgrades_started",
                "kpi_value": 1,
            },
        )
        return upgrade, items

    def _room(self, requester: Any, prompts: int) -> None:
        waiting, limit = self._jobs.room(requester, EVAL_RUN)
        fits = max(0, (limit - waiting) // 2)  # two evaluations for every prompt
        if prompts > fits:
            raise UpgradeNoRoom(fits, prompts)

    def _payloads(self, prompt: str, pin: Pin, model_key: str, replacement_key: str) -> list[dict]:
        """The same request for both models: only ``model`` differs, so a difference cannot come from anything else (MM-D6)."""
        base = {"prompt_name": prompt, "version": pin.prompt_version, "judges": True}
        if pin.dataset_name:
            base["dataset"] = pin.dataset_name
        if pin.judge_model_key:
            base["judge_model"] = pin.judge_model_key
        return [{**base, "model": model_key}, {**base, "model": replacement_key}]

    def _stop_all(self, job_ids: Sequence[str]) -> None:
        for job_id in job_ids:
            self._jobs.stop(job_id)

    # ------------------------------------------------------------ evaluate again
    def evaluate_again(self, requester: Any, org_id: str, upgrade_id: str, prompt: str, pin: Pin) -> Item:
        """Both models on the prompt's published version and golden set as they are now; both earlier runs are replaced."""
        with self.changing:
            return self._evaluate_again(requester, org_id, upgrade_id, prompt, pin)

    def _evaluate_again(self, requester: Any, org_id: str, upgrade_id: str, prompt: str, pin: Pin) -> Item:
        found = self._store.get(org_id, upgrade_id)
        if found is None:
            raise UpgradeNotFound(upgrade_id)
        upgrade, items = found
        item = next((i for i in items if i.prompt_name == prompt), None)
        if item is None:
            raise UpgradeNotFound(f"{upgrade_id}/{prompt}")
        if upgrade.status != OPEN:
            raise UpgradeClosed(f"This upgrade is {upgrade.status}.")
        if item.switched_at and not item.rolled_back_at:
            raise UpgradeConflict("The agents of this prompt already use the replacement; roll back first.")
        states = self._jobs.states([item.baseline_job_id, item.candidate_job_id])
        if any(j.status.open for j in states.values()):
            raise UpgradeConflict("An evaluation of this prompt is still running.")
        with self._starting:
            self._room(requester, 1)
            started = self._jobs.start(
                requester, self._payloads(prompt, pin, upgrade.model_key, upgrade.replacement_key)
            )
            ids = [job_id for job_id, _ in started]
            try:
                self._store.repin(upgrade_id, prompt, pin, ids[0], ids[1])
            except Exception:
                self._stop_all([job_id for job_id, made in started if made])
                raise
        self.logger.info(
            "model_upgrade_item_evaluated",
            extra={"upgrade_id": upgrade_id, "model_key": upgrade.model_key, "count": 1},
        )
        return Item(**{**item.__dict__, **_pinned(pin), "baseline_job_id": ids[0], "candidate_job_id": ids[1]})

    # ------------------------------------------------------------ cancel
    def impact(self, org_id: str, upgrade_id: str) -> Impact:
        upgrade, items = self._found(org_id, upgrade_id)
        impact = Impact()
        if upgrade.status != OPEN:
            impact.block(f"This upgrade is {upgrade.status}.", "Nothing to cancel.")
            return impact
        jobs = self._jobs.states([j for i in items for j in (i.baseline_job_id, i.candidate_job_id)])
        open_jobs = sum(j.status.open for j in jobs.values())
        runs = sum(bool(_run_of(jobs.get(i.baseline_job_id), i.baseline_run_id)) for i in items) + sum(
            bool(_run_of(jobs.get(i.candidate_job_id), i.candidate_run_id)) for i in items
        )
        impact.effects.append(
            f"{count(open_jobs, 'evaluation')} still waiting or running will be stopped."
            if open_jobs
            else "No evaluation is running."
        )
        impact.effects.append(f"{count(runs, 'finished run')} stay in Evaluations; nothing is deleted.")
        if open_jobs:
            impact.effects.append(
                "An evaluation you started yourself with the very same request is shared with this upgrade and stops too."
            )
        on_replacement = [i.prompt_name for i in items if i.switched_at and not i.rolled_back_at]
        if on_replacement:
            impact.effects.append(
                f"{count(len(on_replacement), 'prompt')} already switched keep their agents on the replacement; "
                "roll those back from the item if they should return to the old model."
            )
        impact.effects.append(
            f"{upgrade.model_key} can be replaced again afterwards: a new upgrade of it may be started."
        )
        return impact

    def cancel(self, org_id: str, upgrade_id: str, by: str) -> Upgrade:
        with self.changing:  # not while a switch is writing; a prompt already switched stays switched
            return self._cancel(org_id, upgrade_id, by)

    def _cancel(self, org_id: str, upgrade_id: str, by: str) -> Upgrade:
        upgrade, items = self._found(org_id, upgrade_id)
        if upgrade.status != OPEN:
            raise UpgradeClosed(f"This upgrade is {upgrade.status}.")
        ids = [j for i in items for j in (i.baseline_job_id, i.candidate_job_id) if j]
        self._sync(items, self._jobs.states(ids))  # runs of jobs that finished meanwhile are kept
        self._stop_all(ids)
        self._store.close(upgrade_id, CANCELLED, by)
        self.logger.info(
            "model_upgrade_cancelled",
            extra={"upgrade_id": upgrade_id, "model_key": upgrade.model_key, "count": len(ids)},
        )
        return Upgrade(**{**upgrade.__dict__, "status": CANCELLED, "closed_by": by})

    # ------------------------------------------------------------ read
    def _found(self, org_id: str, upgrade_id: str) -> tuple[Upgrade, list[Item]]:
        found = self._store.get(org_id, upgrade_id)
        if found is None:
            raise UpgradeNotFound(upgrade_id)
        return found

    def _sync(self, items: list[Item], jobs: Mapping[str, Any]) -> None:
        """Run IDs of finished jobs are written to the items (the job's result is cleaned up after a while; the run stays).
        Each is written only where the item still has that job and no run, so a read that began before *evaluate again*
        cannot put an earlier run on the new pin."""
        for item in items:
            base = _run_of(jobs.get(item.baseline_job_id), None) if not item.baseline_run_id else None
            cand = _run_of(jobs.get(item.candidate_job_id), None) if not item.candidate_run_id else None
            if base or cand:
                self._store.set_runs(
                    item.upgrade_id,
                    item.prompt_name,
                    baseline=(item.baseline_job_id, base) if base and item.baseline_job_id else None,
                    candidate=(item.candidate_job_id, cand) if cand and item.candidate_job_id else None,
                )

    def read(self, org_id: str, upgrade_id: str, allow: Allow | None = None) -> dict[str, Any]:
        """The answer of ``GET …/{id}`` (the shape the spec fixes)."""
        upgrade, items = self._found(org_id, upgrade_id)
        if upgrade.status == OPEN and items and all(bool(i.switched_at) or i.decision == "rejected" for i in items):
            last = max(
                (i for i in items),
                key=lambda i: i.switched_at or i.decided_at or datetime.min.replace(tzinfo=timezone.utc),
            )
            self.settle(org_id, upgrade_id, last.switched_by or last.decided_by or upgrade.started_by)
            upgrade, items = self._found(org_id, upgrade_id)
        return self.describe(upgrade, items, allow or Allow())

    def item_view(self, org_id: str, upgrade_id: str, prompt: str) -> ItemView:
        """One item with its state as it is now (the same reading as the page): what a decision, a switch or a rollback
        checks first. UpgradeNotFound for another organization's upgrade and for a prompt that is not in it."""
        upgrade, items = self._found(org_id, upgrade_id)
        item = next((i for i in items if i.prompt_name == prompt), None)
        if item is None:
            raise UpgradeNotFound(f"{upgrade_id}/{prompt}")
        jobs = self._jobs.states([item.baseline_job_id, item.candidate_job_id])
        state, now = self._state(upgrade, item, jobs)
        return ItemView(
            upgrade,
            item,
            state,
            _run_of(jobs.get(item.baseline_job_id), item.baseline_run_id),
            _run_of(jobs.get(item.candidate_job_id), item.candidate_run_id),
            now.readable,
        )

    def settle(self, org_id: str, upgrade_id: str, by: str) -> None:
        """The upgrade is done when every item is switched or rejected. Best effort: a failure here never undoes what was
        changed (the agents), and the next read tries again."""
        try:
            found = self._store.get(org_id, upgrade_id)
            if found is None:
                return
            upgrade, items = found
            if upgrade.status == OPEN and items and all(bool(i.switched_at) or i.decision == "rejected" for i in items):
                self._store.close(upgrade_id, DONE, by)
        except Exception as exc:
            self.logger.warning(
                "model_upgrade_not_closed", extra={"upgrade_id": upgrade_id, "error_type": type(exc).__name__}
            )

    def _state(self, upgrade: Upgrade, item: Item, jobs: Mapping[str, Any]) -> tuple[str, Now]:
        now = self._ctx.current(item.prompt_name, item.dataset_name)
        outdated = (
            upgrade.status == OPEN
            and now.readable  # what cannot be read is not a change
            and (
                now.published != item.prompt_version
                or (item.dataset_version is not None and now.digest != item.dataset_version)
            )
        )
        return item_state(item, jobs.get(item.baseline_job_id), jobs.get(item.candidate_job_id), outdated), now

    def describe(self, upgrade: Upgrade, items: list[Item], allow: Allow | None = None) -> dict[str, Any]:
        allow = allow or Allow()
        ctx = self._ctx
        jobs = self._jobs.states([j for i in items for j in (i.baseline_job_id, i.candidate_job_id)])
        if upgrade.status == OPEN:
            self._sync(items, jobs)
        shown = []
        for item in items:
            baseline, candidate = jobs.get(item.baseline_job_id), jobs.get(item.candidate_job_id)
            state, now = self._state(upgrade, item, jobs)
            is_open = upgrade.status == OPEN
            shown.append(
                {
                    "prompt_name": item.prompt_name,
                    "prompt_version": item.prompt_version,
                    "use_case_id": item.use_case_id,
                    "state": state,
                    "dataset": {"name": item.dataset_name, "version": item.dataset_version, "cases": now.cases},
                    "unread": not now.readable,  # the registry or the golden set could not be read: outdated is not known
                    "scorer_version": item.scorer_version,
                    "judge_model_key": item.judge_model_key,
                    "baseline": _side(baseline, item.baseline_job_id, item.baseline_run_id),
                    "candidate": _side(candidate, item.candidate_job_id, item.candidate_run_id),
                    "cases": None,  # better, same and worse per case: MM4 (evidence view) fills this in
                    "decision": item.decision,
                    "decided": {
                        "by": item.decided_by,
                        "at": item.decided_at.isoformat() if item.decided_at else None,
                        "rationale": item.rationale,
                        "self_approved": bool(item.self_approved),
                    }
                    if item.decision
                    else None,
                    "agents": [{"model_key": upgrade.model_key, **a} for a in item.agents]
                    or ctx.agents(upgrade.model_key, item.use_case_id),
                    "can": {
                        "evaluate": allow.evaluate
                        and is_open
                        and state in ("failed", "outdated", "to_review", "approved", "rejected"),
                        "decide": allow.decide and is_open and state in ("to_review", "approved", "rejected"),
                        "switch": allow.switch and is_open and state == "approved",
                        "rollback": allow.rollback and state == "switched",
                    },
                }
            )
        return {
            "upgrade_id": upgrade.upgrade_id,
            "model_key": upgrade.model_key,
            "replacement_key": upgrade.replacement_key,
            "status": upgrade.status,
            "started_by": upgrade.started_by,
            "started_at": upgrade.started_at.isoformat() if upgrade.started_at else None,
            "closed_at": upgrade.closed_at.isoformat() if upgrade.closed_at else None,
            "cutoff_on": (ctx.cutoff_on(upgrade.model_key).isoformat() if ctx.cutoff_on(upgrade.model_key) else None),
            "items": shown,
        }

    def listed(self, org_id: str, status: str | None, limit: int, offset: int) -> tuple[list[Upgrade], int]:
        return self._store.listed(org_id, status, limit, offset)

    def counts(self, org_id: str, upgrades: list[Upgrade]) -> dict[str, dict[str, int]]:
        """Prompts of each upgrade by state, for the list: the items of the whole page in one read and their jobs in
        another. The list does not know *outdated* (that needs the registry and the golden set of every prompt); the page
        of one upgrade does."""
        items = self._store.items_of([u.upgrade_id for u in upgrades])
        jobs = self._jobs.states(
            [j for rows in items.values() for i in rows for j in (i.baseline_job_id, i.candidate_job_id)]
        )
        counts: dict[str, dict[str, int]] = {}
        for upgrade in upgrades:
            out: dict[str, int] = {}
            for item in items.get(upgrade.upgrade_id, []):
                state = item_state(item, jobs.get(item.baseline_job_id), jobs.get(item.candidate_job_id), False)
                out[state] = out.get(state, 0) + 1
            counts[upgrade.upgrade_id] = out
        return counts


def _pinned(pin: Pin) -> dict[str, Any]:
    return {
        "prompt_version": pin.prompt_version,
        "use_case_id": pin.use_case_id,
        "dataset_name": pin.dataset_name,
        "dataset_version": pin.dataset_version,
        "scorer_version": pin.scorer_version,
        "judge_model_key": pin.judge_model_key,
        "baseline_run_id": None,
        "candidate_run_id": None,
        "decision": None,
    }


def _side(job: Any | None, job_id: str | None, run_id: str | None) -> dict[str, Any]:
    """One model's evaluation: its job, its run and the verdict and score of the finished job."""
    result = (job.result or {}) if job is not None else {}
    return {
        "job_id": job_id,
        "job_status": job.status.value if job is not None else None,
        "run_id": _run_of(job, run_id),
        "verdict": result.get("verdict"),
        "combined_score": result.get("combined_score"),
        "cases": result.get("cases"),
    }
