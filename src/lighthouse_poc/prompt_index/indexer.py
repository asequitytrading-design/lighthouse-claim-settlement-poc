"""Keeps the index equal to MLflow (PF12, ADR-063).

MLflow is the source of truth; this reads it and writes rows. Three ways a prompt gets read:

- ``settle(name)`` right after Nebula changed it (``changes.changing``): the change shows in the index at once;
- ``check()`` every few minutes: the marked prompts first (a change that was not read back), then those never read, then
  the oldest read, a few per round; with many prompts a full pass takes several rounds;
- a prompt that is gone from MLflow leaves the index in two cases only: Nebula deleted it and MLflow now says so
  (``settle``), or a **complete** listing without an error does not name it (``check``). A listing that failed, or stopped
  half way, never empties a page.

Nothing here raises into a caller that is changing a prompt or opening a page: a failure is logged with its type, the mark
stays, and the next check repairs it.
"""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from dataclasses import dataclass
from typing import Any

from .port import ExperimentRow, PromptIndex, PromptSnapshot
from .rows import champion_version, prompt_summary, version_rows

PROMPTS_PER_ROUND = 40  # prompts read in one round of a check
READ_AT_ONCE = 4  # prompts read at the same time inside a round
STALE_SECONDS = 300.0  # a prompt read longer ago than this is due again


class PromptGone(Exception):
    """MLflow answers that the prompt does not exist."""


@dataclass(frozen=True)
class CheckReport:
    kind: str
    result: str  # ok | partial | failed
    read: int = 0
    removed: int = 0
    due: int = 0  # still due after this round
    corrected: int = 0  # prompts whose row differed from MLflow without a mark: changed directly in MLflow
    error_type: str | None = None


def _gone(exc: Exception) -> bool:
    code = getattr(exc, "error_code", None)
    return code in {"RESOURCE_DOES_NOT_EXIST", "NOT_FOUND"}


class PromptIndexer:
    def __init__(
        self,
        registry: Any,
        client: Any,
        index: PromptIndex,
        logger: logging.Logger,
        prompt_filter: str | None = None,
        configured: str | None = None,
        stale_seconds: float = STALE_SECONDS,
        per_round: int = PROMPTS_PER_ROUND,
    ):
        self.registry, self.client, self.index, self.logger = registry, client, index, logger
        self._filter, self._configured = prompt_filter, configured
        self._stale, self._per_round = stale_seconds, per_round

    # ------------------------------------------------------------------ reading MLflow
    def complete_names(self) -> list[str]:
        """Every prompt of the registry location. Any error raises: a partial listing must never be taken as complete."""
        names: list[str] = []
        token = None
        while True:
            page = self.client.search_prompts(filter_string=self._filter, page_token=token)
            names += [p.name for p in page]
            token = getattr(page, "token", None)
            if not token:
                break
        if self._configured and self._configured not in names:
            names.append(self._configured)  # the profile's own prompt counts even where the search does not list it
        return sorted(set(names))

    def snapshot(self, name: str) -> PromptSnapshot:
        """The prompt as MLflow answers now. Raises ``PromptGone`` when it does not exist, any other error as it is."""
        try:
            prompt = self.client.get_prompt(name)
        except Exception as exc:
            if _gone(exc):
                raise PromptGone(name) from exc
            raise
        if prompt is None:
            raise PromptGone(name)
        with span("mlflow", "mlflow.prompt_versions"):
            found = self.registry.versions(
                name
            )  # raises PromptRegistryError on a failed listing; [] when it is missing
        rows = version_rows(found, name, champion_version(found, name, self.registry))
        summary = prompt_summary(name, rows)
        return PromptSnapshot(name, summary, dict(getattr(prompt, "tags", None) or {}), tuple(rows))

    # ------------------------------------------------------------------ one prompt
    def reread(self, name: str, known: dict[str, str] | None = None, drift: list[str] | None = None) -> bool:
        """Read one prompt and write what MLflow says; True when its mark (if any) can go. Never raises.

        ``known`` (the digests before a check) and ``drift`` (collects names) count a prompt whose stored row differs
        from what MLflow says now, for a prompt without a mark: a change made directly in MLflow."""
        try:
            started = self.index.now()
            try:
                snapshot = self.snapshot(name)
            except PromptGone:
                self.index.remove_prompt(name, started)
            else:
                if known is not None and drift is not None and name in known and known[name] != snapshot.digest:
                    drift.append(name)
                self.index.replace_prompt(snapshot, started)
            self.index.clear_mark(name, started)
            return True
        except Exception as exc:  # the mark stays: the next check reads it again
            self.logger.warning("prompt_index_read_failed", extra={"error_type": type(exc).__name__})
            return False

    settle = reread  # right after Nebula's own change

    # ------------------------------------------------------------------ the check
    def check(self) -> CheckReport:
        """One round of the check of prompts (``check_experiments`` is the other kind)."""
        kind = "prompts"
        try:
            started = self.index.now()
            names = self.complete_names()
        except Exception as exc:  # no listing: nothing is removed, nothing is read
            self.index.record_check(kind, "failed", type(exc).__name__)
            self.logger.warning("prompt_index_check_failed", extra={"error_type": type(exc).__name__})
            return CheckReport(kind, "failed", error_type=type(exc).__name__)
        read_at, marks, known = self.index.read_times(), self.index.marks(), self.index.digests()
        drift: list[str] = []
        listed = set(names)
        # a marked prompt first, then one never read, then the oldest read; only those past their age
        stale_before = started.timestamp() - self._stale

        def rank(name: str) -> tuple:
            when = read_at.get(name)
            return (name not in marks, when is not None, when.timestamp() if when else 0.0)

        due = sorted(
            (n for n in names if n in marks or n not in read_at or read_at[n].timestamp() <= stale_before), key=rank
        )
        todo, rest = due[: self._per_round], due[self._per_round :]
        ok = sum(self._read_many([n for n in todo], known, drift, marks))
        removed = 0
        for name in set(read_at) - listed:  # only after a complete listing
            self.index.remove_prompt(name, started)
            self.index.clear_mark(name, started)
            removed += 1
        failed = len(todo) - ok
        result = "ok" if not rest and not failed else "partial"
        self.index.record_check(kind, result, None)
        if drift:
            self.logger.info("prompt_index_checked", extra={"count": len(todo), "corrected": len(drift)})
        return CheckReport(kind, result, read=ok, removed=removed, due=len(rest) + failed, corrected=len(drift))

    def _read_many(self, names: list[str], known: dict[str, str], drift: list[str], marks: dict) -> list[bool]:
        def read(name: str) -> bool:  # a marked prompt is a change Nebula made: its difference is expected
            return self.reread(name, None if name in marks else known, drift)

        if len(names) < 2:
            return [read(n) for n in names]
        with ThreadPoolExecutor(max_workers=READ_AT_ONCE) as pool:  # each thread keeps the caller's context
            return [f.result() for f in [pool.submit(copy_context().run, read, n) for n in names]]

    # ------------------------------------------------------------------ experiments
    def experiment_rows(self) -> list[ExperimentRow]:
        """Every active experiment, paged to the end; any error raises."""
        rows, token = [], None
        while True:
            page = self.client.search_experiments(max_results=500, page_token=token)
            rows += [
                ExperimentRow(str(e.experiment_id), e.name, dict(e.tags or {}), getattr(e, "last_update_time", None))
                for e in page
            ]
            token = getattr(page, "token", None)
            if not token:
                return rows

    def check_experiments(self) -> CheckReport:
        kind = "experiments"
        try:
            started = self.index.now()
            rows = self.experiment_rows()
            self.index.replace_experiments(rows, started, complete=True)
        except Exception as exc:
            self.index.record_check(kind, "failed", type(exc).__name__)
            self.logger.warning("prompt_index_check_failed", extra={"error_type": type(exc).__name__})
            return CheckReport(kind, "failed", error_type=type(exc).__name__)
        self.index.record_check(kind, "ok", None)
        return CheckReport(kind, "ok", read=len(rows))

    def settle_experiment(self, experiment_id: str | None) -> None:
        """After Nebula changed an experiment: read that one (or all, when it is not known yet). Never raises."""
        try:
            started = self.index.now()
            if experiment_id is None:
                self.index.replace_experiments(self.experiment_rows(), started, complete=True)
                return
            e = self.client.get_experiment(str(experiment_id))
            row = ExperimentRow(str(e.experiment_id), e.name, dict(e.tags or {}), getattr(e, "last_update_time", None))
            self.index.replace_experiments([row], started, complete=False)
        except Exception as exc:
            self.logger.warning("prompt_index_read_failed", extra={"error_type": type(exc).__name__})

    def run(self) -> list[CheckReport]:
        """What the schedule and the on-demand job run: prompts, then experiments."""
        return [self.check(), self.check_experiments()]


def prompt_filter_for(profile: Any) -> str | None:
    """The Unity Catalog location filter of ``PromptRegistryService.prompt_names`` (None on a plain MLflow server)."""
    parts = (profile.prompt_name or "").split(".")
    uc = len(parts) == 3 and (profile.registry_uri or "").startswith("databricks-uc")
    return f"catalog = '{parts[0]}' AND schema = '{parts[1]}'" if uc else None
