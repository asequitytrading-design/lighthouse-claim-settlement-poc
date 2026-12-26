"""Keeps the index equal to MLflow (PF12, ADR-063).

MLflow is the source of truth; this reads it and writes rows. Three ways a prompt gets read:

- ``settle(name)`` right after Nebula changed it (``changes.changing``): the change shows in the index at once;
- ``check()`` every few minutes: a pass reads every listed prompt once, the marked ones first (a change that was not read
  back), then those never read, then the oldest read, a few per round; with many prompts a pass takes several rounds, and
  it is complete (``checked_at`` moves) when every prompt was read after the pass started;
- a prompt that is gone from MLflow leaves the index in two cases only: Nebula deleted it and MLflow now says so
  (``settle``), or a **complete** listing without an error does not name it (``check``). A listing that failed, or stopped
  half way, never empties a page.

Nothing here raises into a caller that is changing a prompt or opening a page: a failure is logged with its type, the mark
stays, and the next check repairs it.
"""

from __future__ import annotations

import logging
import time
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from dataclasses import dataclass, replace
from typing import Any

from .port import ExperimentRow, PromptIndex, PromptSnapshot
from .rows import champion_version, prompt_summary, version_rows

PROMPTS_PER_ROUND = 40  # prompts read in one round of a check
READ_AT_ONCE = 4  # prompts read at the same time inside a round
STALE_SECONDS = 300.0  # a new pass starts when the last complete check is older than this
RUN_BUDGET_SECONDS = 120.0  # rounds one run goes on with before it leaves the rest of the pass to the next run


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


def _prompt_tags(prompt) -> dict:
    """The prompt's own tags as the index keeps them: without the experiment list MLflow writes by itself.

    ``register_prompt`` adds that tag in a background thread after the call has returned, so a read may come before
    or after it (X-148). No page takes it from the index; the experiment view asks MLflow."""
    from mlflow.prompt.constants import PROMPT_EXPERIMENT_IDS_TAG_KEY

    return {k: v for k, v in (getattr(prompt, "tags", None) or {}).items() if k != PROMPT_EXPERIMENT_IDS_TAG_KEY}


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
        if self._configured and self._configured not in names and self._exists(self._configured):
            names.append(self._configured)  # the profile's own prompt counts even where the search does not list it
        return sorted(set(names))

    def _exists(self, name: str) -> bool:
        """Whether MLflow has the prompt (a prompt the profile names but nobody registered yet is not a prompt)."""
        try:
            return self.client.get_prompt(name) is not None
        except Exception as exc:
            if _gone(exc):
                return False
            raise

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
        found = self.registry.versions(name, strict=True)  # raises when a listing, a detail or an alias read failed
        rows = version_rows(found, name, champion_version(found, name, self.registry))
        summary = prompt_summary(name, rows)
        return PromptSnapshot(name, summary, _prompt_tags(prompt), tuple(rows))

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
        """One round of the check of prompts (``check_experiments`` is the other kind).

        A **pass** reads every listed prompt once: it starts when the last complete check is older than ``stale_seconds``,
        and it is complete when every listed prompt was read after the pass started, over as many rounds as it needs.
        An unfinished pass is continued by the next round (and ``run`` goes on at once); a round never starts over.
        Outside a pass only what is marked or never read is due."""
        kind = "prompts"
        try:
            started = self.index.now()
            names = self.complete_names()
            state = self.index.state()["checks"].get(kind) or {}
            pass_at = self.index.pass_started()
            last = state.get("checked_at")
            if pass_at is None and (last is None or last.timestamp() <= started.timestamp() - self._stale):
                pass_at = started
                self.index.start_pass(started)
        except Exception as exc:  # no listing: nothing is removed, nothing is read
            self.index.record_check(kind, "failed", type(exc).__name__)
            self.logger.warning("prompt_index_check_failed", extra={"error_type": type(exc).__name__})
            return CheckReport(kind, "failed", error_type=type(exc).__name__)
        read_at, marks, known = self.index.read_times(), self.index.marks(), self.index.digests()
        drift: list[str] = []
        listed = set(names)

        def unread(name: str) -> bool:  # a marked prompt is retried on its own: it never holds the pass back
            if name in marks:
                return False
            return name not in read_at or (pass_at is not None and read_at[name] < pass_at)

        def rank(name: str) -> tuple:  # never read first, then the oldest read
            when = read_at.get(name)
            return (when is not None, when.timestamp() if when else 0.0)

        # a marked prompt that is not listed is read too: it may never have been created (a change that failed half way)
        retry = sorted(marks, key=lambda n: (marks[n].timestamp(), n))
        pass_due = sorted((n for n in listed if unread(n)), key=rank)
        share = min(len(retry), max(1, self._per_round // 2))  # marked ones never starve the pass, nor it them
        take = pass_due[: self._per_round - share]
        todo = retry[: self._per_round - len(take)] + take
        left_pass = pass_due[len(take) :]
        unretried = len(retry) - (len(todo) - len(take))
        results = self._read_many(todo, known, drift, marks)
        ok = sum(results)
        for name, good in zip(todo, results):
            if not good and name not in marks:
                self._mark_unread(name)  # a prompt that cannot be read is marked: pages must not trust its row
        removed = 0
        for name in set(read_at) - listed:  # only after a complete listing
            self.index.remove_prompt(name, started)
            self.index.clear_mark(name, started)
            removed += 1
        failed = len(todo) - ok
        complete = pass_at is not None and not left_pass
        result = "ok" if not left_pass and not unretried and not failed else "partial"
        if complete:
            self.index.end_pass()  # the pass is complete: one that could not be read is marked, not waited for
        if complete or state.get("result") != result:
            self.index.record_check(kind, result, None, complete_at=pass_at if complete else None)
        if drift:
            self.logger.info("prompt_index_checked", extra={"count": len(todo), "corrected": len(drift)})
        return CheckReport(
            kind, result, read=ok, removed=removed, due=len(left_pass) + unretried + failed, corrected=len(drift)
        )

    def _mark_unread(self, name: str) -> None:
        try:
            self.index.mark(name)
        except Exception as exc:
            self.logger.warning("prompt_index_mark_failed", extra={"error_type": type(exc).__name__})

    def compare(self) -> dict[str, list[str]]:
        """What differs between MLflow and the index, by name, reading MLflow for every prompt (a diagnostic, not a round
        of the check): ``missing`` (in MLflow, not indexed), ``extra`` (indexed, not in MLflow), ``differing`` (the digest
        of the row is not the digest of what MLflow says: versions, aliases, tags or review state), ``marked``. Raises
        when MLflow cannot be read: no answer is not "equal"."""
        listed, digests = self.complete_names(), self.index.digests()
        shared = [n for n in listed if n in digests]
        with ThreadPoolExecutor(max_workers=READ_AT_ONCE) as pool:
            now = list(pool.map(lambda n: self._digest_or_none(n), shared))
        return {
            "missing": [n for n in listed if n not in digests],
            "extra": sorted(set(digests) - set(listed)),
            "differing": [n for n, d in zip(shared, now) if d != digests[n]],
            "marked": sorted(self.index.marks()),
        }

    def _digest_or_none(self, name: str) -> str | None:
        try:
            return self.snapshot(name).digest
        except PromptGone:
            return None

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
        self.index.record_check(kind, "ok", None, complete_at=started)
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

    def run(self, budget_seconds: float = RUN_BUDGET_SECONDS) -> list[CheckReport]:
        """What the schedule and the on-demand job run: rounds of prompts until the pass is complete (or the budget is
        used up: the next run continues it), then experiments. The prompts report adds up the rounds."""
        deadline = time.monotonic() + budget_seconds
        last = total = self.check()
        # on while the *last* round read something: a prompt that keeps failing is not read again at once
        while last.result == "partial" and last.read > 0 and time.monotonic() < deadline:
            last = self.check()
            total = replace(
                last,
                read=total.read + last.read,
                removed=total.removed + last.removed,
                corrected=total.corrected + last.corrected,
            )
        return [total, self.check_experiments()]


def prompt_filter_for(profile: Any) -> str | None:
    """The Unity Catalog location filter of ``PromptRegistryService.prompt_names`` (None on a plain MLflow server)."""
    parts = (profile.prompt_name or "").split(".")
    uc = len(parts) == 3 and (profile.registry_uri or "").startswith("databricks-uc")
    return f"catalog = '{parts[0]}' AND schema = '{parts[1]}'" if uc else None
