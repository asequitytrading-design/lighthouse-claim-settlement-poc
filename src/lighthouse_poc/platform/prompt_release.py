"""prompt_release (revision 0020, ADR-038): the published prompt each agent runs, and the one before it.

Slot ``current`` holds the version an agent runs today (its text, the model it was approved on, the release
decision behind it); slot ``previous`` the version it ran before. The rows are handed over on publish, written
when an agent is created or changes its prompt, retired with the agent or the prompt, and filled for every agent
by ``lighthouse platform releases sync``. Like ``agent`` the table is SCD2 (``platform/scd2.py``): every change
adds a version of a row and closes the old one; nothing is deleted.

``plan_releases`` decides what each agent should have (pure, testable); ``PromptReleaseWriter`` builds the SQL
through the dialect. Writing a release must never undo the action that caused it: callers log a failure and go on.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable, Iterable

from .scd2 import CURRENT, Scd2Change, bulk_change, change_time

TABLE = "prompt_release"
SLOT_CURRENT, SLOT_PREVIOUS = "current", "previous"  # defaults; config/lifecycle.yaml releases.slots
KEY = ("agent_id", "prompt_name", "slot")
COLUMNS = [
    "agent_id",
    "prompt_name",
    "slot",
    "prompt_version",
    "template",
    "model_key",
    "release_decision_id",
    "published_at",
    "created_by",
    "created_at",
    "updated_at",
    "is_active",
    "retired_at",
    "retired_by",
    "valid_from",
    "valid_to",
    "is_current",
]
PUBLISHED_AT_TAG = "published_at"  # review key (version tag lighthouse_approval_published_at)


@dataclass(frozen=True)
class Release:
    """One agent's current release of one prompt."""

    agent_id: str
    prompt_name: str
    prompt_version: str
    template: str
    model_key: str | None
    release_decision_id: str | None
    published_at: datetime


def _parse(value: Any, default: datetime) -> datetime:
    if isinstance(value, datetime):
        return value
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return default


def plan_releases(
    entries: Iterable[Any],
    prompt_name: Callable[[str], str],
    versions: Callable[[str], list[dict]],
    model_of_run: Callable[[str, str | None], str | None] = lambda prompt, run_id: None,
    now: Callable[[], datetime] = change_time,
) -> list[Release]:
    """The current release of every agent that is not retired and runs a published prompt. ``prompt_name``
    qualifies an agent's short prompt name; ``versions`` are the Prompt Registry's rows of a prompt (status,
    template, review); ``model_of_run`` gives the model an approval's evaluation run used."""
    planned, cache = [], {}
    for entry in entries:
        if getattr(entry, "retired", False) or entry.status == "retired" or entry.version is None:
            continue
        name = prompt_name(entry.version.prompt_name)
        if name not in cache:
            try:
                cache[name] = versions(name)
            except Exception:  # an unreadable prompt: no release for it now, the next sync tries
                cache[name] = []
        published = next((v for v in cache[name] if v.get("status") == "published"), None)
        if published is None:
            continue
        review = published.get("review") or {}
        planned.append(
            Release(
                agent_id=entry.agent_id,
                prompt_name=name,
                prompt_version=str(published["version"]),
                template=published.get("template") or "",
                model_key=model_of_run(name, review.get("run_id")),
                release_decision_id=review.get("record_id"),
                published_at=_parse(review.get(PUBLISHED_AT_TAG), now()),
            )
        )
    return planned


class PromptReleaseWriter:
    """SQL for prompt_release changes (``table`` fully qualified; ``decisions`` the release_decision table, whose
    ``model_key`` is used when the caller does not know the approval's model)."""

    def __init__(
        self,
        table: str,
        dialect,
        decisions: str | None = None,
        clock: Callable[[], datetime] = change_time,
        lifecycle=None,
    ):
        from ..lifecycle import load_lifecycle

        self.table, self.lit, self.decisions, self.clock = table, dialect.literal, decisions, clock
        self.life = lifecycle or load_lifecycle()
        self.current_slot, self.previous_slot = self.life.slot_current, self.life.slot_previous

    def _key(self, agent_id: str, prompt_name: str, slot: str) -> Scd2Change:
        return Scd2Change(
            self.table, {"agent_id": agent_id, "prompt_name": prompt_name, "slot": slot}, COLUMNS, self.lit
        )

    def _model(self, release: Release) -> str:
        known = self.lit(release.model_key)
        if not self.decisions or not release.release_decision_id:
            return known
        return (
            f"COALESCE((SELECT MAX(d.model_key) FROM {self.decisions} d "
            f"WHERE d.decision_id = {self.lit(release.release_decision_id)}), {known})"
        )

    def release(self, release: Release, actor: str | None) -> list[str]:
        """Hand a published version over: the current one moves to ``previous``, the new one becomes ``current``.
        Re-runnable: nothing changes when the version is already the agent's current release."""
        at, q = self.clock(), self.lit
        a, p, v = q(release.agent_id), q(release.prompt_name), q(release.prompt_version)
        mine = f"agent_id = {a} AND prompt_name = {p}"
        stamp = q(at)
        previous = (
            f"INSERT INTO {self.table} ({', '.join(COLUMNS)})\n"
            f"SELECT agent_id, prompt_name, {q(self.previous_slot)}, prompt_version, template, model_key, "
            f"release_decision_id, published_at, created_by, created_at, {stamp}, is_active, retired_at, "
            f"retired_by, {stamp}, NULL, FALSE FROM {self.table}\n"
            f"WHERE {mine} AND slot = {q(self.current_slot)} AND {CURRENT} AND is_active = TRUE AND prompt_version <> {v}"
        )
        values = [
            a,
            p,
            q(self.current_slot),
            v,
            q(release.template),
            self._model(release),
            q(release.release_decision_id),
            q(release.published_at),
            q((actor or "")[:200] or self.life.app_actor),
            stamp,
            stamp,
            "TRUE",
            "NULL",
            "NULL",
            stamp,
            "NULL",
            "FALSE",
        ]
        current = (
            f"INSERT INTO {self.table} ({', '.join(COLUMNS)})\n"
            f"SELECT {', '.join(values)}\n"
            f"WHERE NOT EXISTS (SELECT 1 FROM {self.table} WHERE {mine} AND slot = {q(self.current_slot)} "
            f"AND {CURRENT} AND is_active = TRUE AND prompt_version = {v})"
        )
        kept = (
            [previous, self._key(release.agent_id, release.prompt_name, self.previous_slot).flip(at)]
            if self.life.keep_previous
            else []
        )
        return kept + [current, self._key(release.agent_id, release.prompt_name, self.current_slot).flip(at)]

    def retire(
        self,
        actor: str | None,
        agent_id: str | None = None,
        prompt_name: str | None = None,
        except_prompt: str | None = None,
    ) -> list[str]:
        """Retire the releases of an agent, of a prompt, or of an agent's other prompts (it moved to ``except_prompt``)."""
        at, q = self.clock(), self.lit
        terms = [("is_active", "=", "TRUE")]
        if agent_id is not None:
            terms.append(("agent_id", "=", q(agent_id)))
        if prompt_name is not None:
            terms.append(("prompt_name", "=", q(prompt_name)))
        if except_prompt is not None:
            terms.append(("prompt_name", "<>", q(except_prompt)))
        scope = lambda prefix: " AND ".join(f"{prefix}{c} {op} {v}" for c, op, v in terms)
        values = {"is_active": False, "retired_at": at, "retired_by": (actor or "")[:200] or None, "updated_at": at}
        return bulk_change(self.table, KEY, COLUMNS, scope, values, at, self.lit)


class PromptReleases:
    """When releases change, for the API and the CLI. Every method is best effort: it logs a failure and returns a
    status ("written", "skipped" or "failed"); the publish, edit or retirement that caused it has happened already."""

    def __init__(
        self,
        writer: Callable[[], PromptReleaseWriter],
        execute: Callable[[list[str]], Any],
        entries: Callable[[], list[Any]],
        prompt_name: Callable[[str], str],
        versions: Callable[[str], list[dict]],
        logger,
        model_of_run: Callable[[str, str | None], str | None] = lambda prompt, run_id: None,
    ):
        self._writer, self._execute, self._entries = writer, execute, entries
        self._prompt_name, self._versions, self._model_of_run, self.logger = prompt_name, versions, model_of_run, logger

    def _run(self, event: str, build: Callable[[], list[str]], **extra) -> str:
        from ..lifecycle import load_lifecycle

        if not load_lifecycle().releases_enabled:  # config/lifecycle.yaml releases.enabled
            return "skipped"
        try:
            statements = build()
            if statements:
                self._execute(statements)
        except Exception as exc:  # no platform tables, schema behind, warehouse down
            self.logger.warning(
                "prompt_release_not_written", extra={"event": event, "error_type": type(exc).__name__, **extra}
            )
            return "failed"
        self.logger.info("prompt_release_written", extra={"event": event, "statements": len(statements), **extra})
        return "written" if statements else "skipped"

    def _plan(self, entries: list[Any]) -> list[Release]:
        return plan_releases(entries, self._prompt_name, self._versions, self._model_of_run)

    def published(self, prompt: str, actor: str | None) -> str:
        """A version of ``prompt`` was published: every agent running it gets it as its current release."""

        def build():
            short = prompt.rsplit(".", 1)[-1]
            running = [
                e
                for e in self._entries()
                if e.version is not None and e.version.prompt_name.rsplit(".", 1)[-1] == short
            ]
            writer = self._writer()
            return [sql for r in self._plan(running) for sql in writer.release(r, actor)]

        return self._run("published", build, prompt_name=prompt)

    def agent_saved(self, agent_id: str, actor: str | None) -> str:
        """An agent was created or edited: its other prompts' releases end, its published prompt is released to it."""

        def build():
            entry = next((e for e in self._entries() if e.agent_id == agent_id), None)
            if entry is None or entry.version is None:
                return []
            writer, prompt = self._writer(), self._prompt_name(entry.version.prompt_name)
            return [
                *writer.retire(actor, agent_id=agent_id, except_prompt=prompt),
                *[sql for r in self._plan([entry]) for sql in writer.release(r, actor)],
            ]

        return self._run("agent_saved", build, agent_id=agent_id)

    def agent_retired(self, agent_id: str, actor: str | None) -> str:
        return self._run("agent_retired", lambda: self._writer().retire(actor, agent_id=agent_id), agent_id=agent_id)

    def prompt_retired(self, prompt: str, actor: str | None) -> str:
        return self._run("prompt_retired", lambda: self._writer().retire(actor, prompt_name=prompt), prompt_name=prompt)

    def sync(self, actor: str | None = None) -> tuple[str, int]:
        """Every agent that is not retired gets its published prompt as its current release (re-runnable)."""
        planned: list[Release] = []

        def build():
            writer = self._writer()
            planned.extend(self._plan(self._entries()))
            return [sql for r in planned for sql in writer.release(r, actor or writer.life.sync_actor)]

        return self._run("sync", build), len(planned)


def sync_for_profile(profile, logger) -> tuple[str, int, str]:
    """(status, releases, table) of ``PromptReleases.sync`` on a profile's platform tables, for the CLI, local setup
    and notebook 02: run after the migrations, so a new deployment's agents get their published prompts at once."""
    from ..prompts import resolve_prompt  # the app's own resolution of a prompt's full name
    from ..prompt_service import PromptRegistryService
    from .agent_registry import AgentRegistry
    from .queries import queries_for
    from .runtime import platform_names, platform_sql

    names = platform_names(profile)
    queries = queries_for(profile)
    query, execute = platform_sql(profile, logger)
    registry = PromptRegistryService(profile, logger, background=False, ttl=0)
    mkt = names.table(TABLE).rsplit(".", 1)[0]
    releases = PromptReleases(
        lambda: PromptReleaseWriter(f"{mkt}.{TABLE}", queries.dialect, decisions=f"{mkt}.release_decision"),
        lambda statements: [execute(sql) for sql in statements],
        lambda: AgentRegistry(query, queries, logger).entries()[0],
        lambda short: resolve_prompt(profile, short),
        registry.versions,
        logger,
    )
    status, count = releases.sync()
    return status, count, f"{mkt}.{TABLE}"
