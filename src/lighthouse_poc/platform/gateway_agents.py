"""Agents in the AI gateway (revision 0022, ADR-039): the Agent Registry is the source of truth, the gateway follows.

Every agent that is not retired exists in the gateway with its organization; a person creates its key. A save writes
the gateway at once and never fails because of it: the row says *failed* and the regular check tries again.

``check`` compares both sides and repairs the gateway. It lists the gateway **before** it reads the registry: an agent
is always saved in the registry first, so whatever the gateway already has must be in a registry read afterwards, and
an agent created during the check is never taken for a leftover. It changes nothing when the registry cannot be read.
"""

from __future__ import annotations

import logging
import secrets
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Iterable

from ..exceptions import GatewayAdminError, GatewayAdminOff, GatewayRegistryUnavailable
from .agent_registry import RUNTIMES
from .gateway_admin import GatewayAdmin, GatewayIdentity, GatewayKey
from .gateway_models import GatewayModels

TABLE = "gateway_agent"
KEY_PREFIX = "neb_"
IN_SYNC, FAILED, WAITING = "in_sync", "failed", "waiting"
_VALUES = (
    "sync_status",
    "sync_detail",
    "key_ref",
    "key_created_at",
    "key_created_by",
    "allowed_models",
    "stopped_at",
    "stopped_by",
    "stop_reason",
)


@dataclass(frozen=True)
class CheckResult:
    agents: int
    added: int = 0
    corrected: int = 0
    removed: int = 0
    failed: int = 0

    @property
    def changes(self) -> int:
        return self.added + self.corrected + self.removed


@dataclass
class LastCheck:
    """The last check of this app process; the pages show it."""

    at: datetime | None = None
    result: CheckResult | None = None
    error: str | None = None  # GatewayAdminError.code


@dataclass(frozen=True)
class IssuedKey:
    key: str = field(repr=False)  # shown once, never stored or logged
    created_at: datetime = None
    replaced: bool = False
    old_key_removed: bool = True


class GatewayAgents:
    def __init__(
        self,
        admin: GatewayAdmin,
        entries: Callable[[], tuple[list[Any], dict]],
        query: Callable[[str], list[dict]],
        execute: Callable[[list[str]], Any],
        table: Callable[[], str],
        dialect: Callable[[], Any],
        logger: logging.Logger,
        clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
        models: GatewayModels | None = None,
        can_change: bool = False,
    ):
        self.models, self.can_change = models, can_change  # can_change: a connection may be saved later (ADR-042)
        self.admin, self._entries, self._query, self._execute = admin, entries, query, execute
        self._table, self._dialect, self._logger, self._clock = table, dialect, logger, clock
        self._checking = threading.Lock()
        self.last = LastCheck()

    @property
    def routes(self) -> tuple[str, ...]:
        return tuple(a.route for a in self.models.aliases) if self.models else ()

    @property
    def enabled(self) -> bool:
        return self.admin.enabled

    # -------------------------------------------------------------- rows
    def rows(self) -> dict[str, dict]:
        return {r["agent_id"]: r for r in self._query(f"SELECT agent_id, {', '.join(_VALUES)} FROM {self._table()}")}

    def _write(self, agent_id: str, known: dict | None, **changes: Any) -> None:
        """Update in place, or insert; nothing is written when nothing changed."""
        if known is not None and all(known.get(c) == v for c, v in changes.items()):
            return
        table, q, now = self._table(), self._dialect().literal, self._clock()
        values = {c: (known or {}).get(c) for c in _VALUES} | changes
        sets = ", ".join(f"{c} = {q(v)}" for c, v in changes.items())
        columns = ["agent_id", *_VALUES, "created_at", "updated_at"]
        row = [agent_id, *(values[c] for c in _VALUES), now, now]
        self._execute(
            [
                f"UPDATE {table} SET {sets}, updated_at = {q(now)} WHERE agent_id = {q(agent_id)}",
                f"INSERT INTO {table} ({', '.join(columns)})\nSELECT {', '.join(q(v) for v in row)}\n"
                f"WHERE NOT EXISTS (SELECT 1 FROM {table} WHERE agent_id = {q(agent_id)})",
            ]
        )

    def _wanted(self, entry: Any, row: dict | None) -> GatewayIdentity:
        """The agent as the gateway should have it. An alias added later is closed for an agent with a choice. An agent
        that is stopped, or paused in the registry, keeps its entry and key and may call nothing."""
        from ..access.model import DEFAULT_ORG_ID

        allowed = allowed_models(row)
        halted = entry.status == "paused" or (row or {}).get("stopped_at") is not None
        blocked = (
            self.routes if halted else () if allowed is None else tuple(r for r in self.routes if r not in allowed)
        )
        return GatewayIdentity(entry.agent_id, entry.org_id or DEFAULT_ORG_ID, blocked)

    def _forget(self, agent_id: str) -> None:
        self._execute([f"DELETE FROM {self._table()} WHERE agent_id = {self._dialect().literal(agent_id)}"])

    # -------------------------------------------------------------- changes in the registry
    def agent_saved(self, entry: Any) -> str:
        """The agent was created or edited. "in_sync", "failed" (tried again by the check) or "off"."""
        return self._follow(
            entry.agent_id,
            "saved",
            lambda: self.admin.put_agent(self._wanted(entry, self.rows().get(entry.agent_id))),
            lambda: self._write(entry.agent_id, None, sync_status=IN_SYNC, sync_detail=None),
        )

    def agent_retired(self, agent_id: str) -> str:
        """The agent was retired: its access and its keys go."""
        return self._follow(
            agent_id, "retired", lambda: self.admin.remove_agent(agent_id), lambda: self._forget(agent_id)
        )

    def _follow(self, agent_id: str, event: str, change: Callable[[], None], record: Callable[[], None]) -> str:
        if not self.enabled:
            return "off"
        started = time.monotonic()
        try:
            change()
        except Exception as exc:  # the save stands; the check tries again
            code = getattr(exc, "code", "refused")
            self._logger.warning(
                "gateway_agent_not_written",
                extra={"agent_id": agent_id, "event": event, "reason": code, "error_type": type(exc).__name__},
            )
            self._quietly(agent_id, lambda: self._write(agent_id, None, sync_status=FAILED, sync_detail=code))
            return FAILED
        self._quietly(agent_id, record)
        self._logger.info(
            "gateway_agent_written",
            extra={
                "agent_id": agent_id,
                "event": event,
                "kpi_name": "gateway_sync_delay",
                "kpi_value": round(time.monotonic() - started, 3),
            },
        )
        return IN_SYNC

    def _quietly(self, agent_id: str, write: Callable[[], None]) -> None:
        """The gateway was changed; a row that cannot be written is corrected by the next check."""
        try:
            write()
        except Exception as exc:
            self._logger.warning(
                "gateway_agent_row_not_written", extra={"agent_id": agent_id, "error_type": type(exc).__name__}
            )

    # -------------------------------------------------------------- keys
    def issue_key(self, entry: Any, actor: str) -> IssuedKey:
        """A new key for the agent; the ones it had stop working. The value is returned once and kept nowhere."""
        self._must_be_on()
        with self._checking:  # a check that listed the old keys must not overwrite this
            agent_id, value = entry.agent_id, KEY_PREFIX + secrets.token_urlsafe(32)
            self.admin.put_agent(self._wanted(entry, self.rows().get(agent_id)))
            old = self.admin.keys(agent_id)
            new = self.admin.add_key(agent_id, value)
            removed = True
            for key in old:  # after the new one works: a failure leaves the agent running
                try:
                    self.admin.remove_key(agent_id, key.ref)
                except GatewayAdminError as exc:
                    removed = False
                    self._logger.warning(
                        "gateway_old_key_not_removed", extra={"agent_id": agent_id, "reason": exc.code}
                    )
            created = _when(new) or self._clock()
            self._quietly(
                agent_id,
                lambda: self._write(
                    agent_id,
                    None,
                    sync_status=IN_SYNC,
                    sync_detail=None,
                    key_ref=new.ref,
                    key_created_at=created,
                    key_created_by=actor,
                ),
            )
            self._logger.info(
                "gateway_key_created", extra={"agent_id": agent_id, "principal_id": actor, "replaced": bool(old)}
            )
            return IssuedKey(value, created, bool(old), removed)

    def remove_keys(self, entry: Any, actor: str) -> None:
        """The agent keeps its entry and loses its access."""
        self._must_be_on()
        with self._checking:
            for key in self.admin.keys(entry.agent_id):
                self.admin.remove_key(entry.agent_id, key.ref)
            self._quietly(
                entry.agent_id,
                lambda: self._write(
                    entry.agent_id,
                    None,
                    sync_status=IN_SYNC,
                    sync_detail=None,
                    key_ref=None,
                    key_created_at=None,
                    key_created_by=None,
                ),
            )
            self._logger.info("gateway_key_removed", extra={"agent_id": entry.agent_id, "principal_id": actor})

    def set_models(self, entry: Any, models: Iterable[str] | None, actor: str) -> str:
        """The aliases the agent may call; None: all of them. The choice is stored first: if the gateway does not take
        it now ("failed"), the regular check writes it."""
        self._must_be_on()
        with self._checking:
            text = None if models is None else ",".join(r for r in self.routes if r in set(models))
            self._write(entry.agent_id, None, sync_status=WAITING, sync_detail=None, allowed_models=text)
            self._logger.info(
                "gateway_models_allowed",
                extra={"agent_id": entry.agent_id, "principal_id": actor, "reason": "all" if text is None else text},
            )
            return self._apply(entry, "models")

    def _apply(self, entry: Any, event: str) -> str:
        """Write the agent as its row says now."""
        return self._follow(
            entry.agent_id,
            event,
            lambda: self.admin.put_agent(self._wanted(entry, self.rows().get(entry.agent_id))),
            lambda: self._write(entry.agent_id, None, sync_status=IN_SYNC, sync_detail=None),
        )

    # -------------------------------------------------------------- stop and resume
    def stop(self, entry: Any, actor: str, reason: str | None = None) -> str:
        """No more model calls until an administrator resumes the agent; its key stays. "failed": the gateway has not
        taken it yet, so calls still go through until the regular check writes it."""
        return self._halt(entry, actor, "stopped", self._clock(), actor, (reason or "").strip() or None)

    def resume(self, entry: Any, actor: str) -> str:
        return self._halt(entry, actor, "resumed", None, None, None)

    def _halt(self, entry: Any, actor: str, event: str, at: datetime | None, by: str | None, reason: str | None) -> str:
        self._must_be_on()
        with self._checking:
            self._write(
                entry.agent_id,
                None,
                sync_status=WAITING,
                sync_detail=None,
                stopped_at=at,
                stopped_by=by,
                stop_reason=reason,
            )
            self._logger.info("gateway_agent_" + event, extra={"agent_id": entry.agent_id, "principal_id": actor})  # noqa: G003 (the event is one of a fixed set)
            return self._apply(entry, event)

    def is_stopped(self, agent_id: str) -> bool:
        """For agents that run inside the app: they call with the platform's key, so the gateway cannot refuse them.
        A row that cannot be read does not stop them; the log says so."""
        if not self.enabled:
            return False
        try:
            return (self.rows().get(agent_id) or {}).get("stopped_at") is not None
        except Exception as exc:
            self._logger.warning(
                "gateway_stop_not_checked", extra={"agent_id": agent_id, "error_type": type(exc).__name__}
            )
            return False

    def _must_be_on(self) -> None:
        if not self.enabled:
            raise GatewayAdminOff("gateway.admin.kind is none")

    # -------------------------------------------------------------- compare and repair
    def check(self) -> CheckResult:
        """Make the gateway match the registry (one check at a time). Raises when either side cannot be read."""
        self._must_be_on()
        with self._checking:
            try:
                result = self._check()
            except Exception as exc:
                self.last = LastCheck(self._clock(), None, getattr(exc, "code", "refused"))
                self._logger.warning(
                    "gateway_check_failed", extra={"reason": self.last.error, "error_type": type(exc).__name__}
                )
                raise
            self.last = LastCheck(self._clock(), result, None)
            if result.changes or result.failed:
                self._logger.info(
                    "gateway_check_repaired",
                    extra={
                        "agents": result.agents,
                        "added": result.added,
                        "corrected": result.corrected,
                        "removed": result.removed,
                        "failed": result.failed,
                        "kpi_name": "gateway_differences_repaired",
                        "kpi_value": result.changes,
                    },
                )
            return result

    def _check(self) -> CheckResult:
        present = self.admin.agents()  # first: see the module doc
        entries, registry = self._entries()
        if registry.get("source") != "registry":
            raise GatewayRegistryUnavailable("the agent registry cannot be read")
        wanted = {e.agent_id: e for e in entries if not e.retired}
        rows, guarded = self.rows(), set()
        added = corrected = removed = failed = 0
        for agent_id, entry in wanted.items():
            state, target = present.get(agent_id), self._wanted(entry, rows.get(agent_id))
            try:
                for route in set(target.blocked) - guarded:
                    corrected += self.admin.guard(route)
                    guarded.add(route)
                if state is None or not self.admin.matches(state, target):
                    self.admin.put_agent(target)
                    added, corrected = added + (state is None), corrected + (state is not None)
            except GatewayAdminError as exc:
                failed += 1
                self._write(agent_id, rows.get(agent_id), sync_status=FAILED, sync_detail=exc.code)
                continue
            self._write(
                agent_id,
                rows.get(agent_id),
                sync_status=IN_SYNC,
                sync_detail=None,
                **_key_changes(rows.get(agent_id), state.keys if state else ()),
            )
        for agent_id in sorted(set(present) - set(wanted)):
            try:
                self.admin.remove_agent(agent_id)
                removed += 1
            except GatewayAdminError:
                failed += 1
        for agent_id in sorted(set(rows) - set(wanted)):
            self._forget(agent_id)
        if self.models is not None:
            changed, missed = self.models.check()
            corrected, failed = corrected + changed, failed + missed
        return CheckResult(len(wanted), added, corrected, removed, failed)

    # -------------------------------------------------------------- for the pages
    def status_of(self, entries: Iterable[Any]) -> list[dict]:
        rows = self.rows()
        listed = []
        for e in entries:
            if e.retired:
                continue
            row = rows.get(e.agent_id) or {}
            created = row.get("key_created_at")
            listed.append(
                {
                    "agent_id": e.agent_id,
                    "name": e.display_name,
                    "status": row.get("sync_status") or WAITING,
                    "reason": row.get("sync_detail"),
                    "key": "active" if row.get("key_ref") else "lost" if created else "none",
                    "key_created_at": str(created) if created else None,
                    "models": allowed_models(row),
                    "runs_in_app": e.runtime in RUNTIMES,  # calls with the platform's key: needs none of its own
                    "paused": e.status == "paused",
                    "stop_reason": row.get("stop_reason"),
                    "stopped_at": str(row["stopped_at"]) if row.get("stopped_at") else None,
                }
            )
        return listed


def allowed_models(row: dict | None) -> list[str] | None:
    """The aliases a person chose for the agent; None: all."""
    text = (row or {}).get("allowed_models")
    return None if text is None else [r for r in text.split(",") if r]


def gateway_agents_for(
    profile: Any,
    entries: Callable[[], tuple[list[Any], dict]],
    query: Callable[[str], list[dict]],
    execute: Callable[[list[str]], Any],
    table: Callable[[str], str],
    dialect: Callable[[], Any],
    logger: logging.Logger,
) -> GatewayAgents:
    """Agents and aliases of the profile's gateway. ``table`` gives a platform table's full name."""
    from . import gateway_models as gm
    from .gateway_admin import gateway_admin_for

    admin = gateway_admin_for(profile, logger)
    models = gm.GatewayModels(
        admin,
        lambda: gm.aliases_of(profile),
        lambda: profile.gateway.admin.models,
        query,
        execute,
        lambda: table(gm.TABLE),
        dialect,
        logger,
    )
    return GatewayAgents(
        admin,
        entries,
        query,
        execute,
        lambda: table(TABLE),
        dialect,
        logger,
        models=models,
        can_change=getattr(profile, "connection", None) is not None,
    )


def _when(key: GatewayKey) -> datetime | None:
    return datetime.fromtimestamp(key.created_at, timezone.utc) if key.created_at is not None else None


def _key_changes(row: dict | None, keys: tuple[GatewayKey, ...]) -> dict:
    """What the gateway's keys mean for the row: unchanged, a key we did not record, or a key that is gone
    (``key_ref`` empties and ``key_created_at`` stays, so the page can say that it was lost)."""
    known = (row or {}).get("key_ref")
    if any(k.ref == known for k in keys):
        return {}
    if keys:
        return {"key_ref": keys[0].ref, "key_created_at": _when(keys[0]), "key_created_by": None}
    return {"key_ref": None} if known else {}


def gateway_agents_from_profile(profile: Any, logger: logging.Logger) -> GatewayAgents:
    """``gateway_agents_for`` on the profile's own platform store, for processes outside the app (the CLI and the
    worker's schedule, Q10). Statements of one change run in order, as the CLI always ran them."""
    from .agent_registry import AgentRegistry
    from .queries import queries_for
    from .runtime import platform_names, platform_sql

    names = platform_names(profile)
    queries = queries_for(profile)
    query, execute = platform_sql(profile, logger)
    return gateway_agents_for(
        profile,
        lambda: AgentRegistry(query, queries, logger).entries(),
        query,
        lambda statements: [execute(sql) for sql in statements],
        names.table,
        lambda: queries.dialect,
        logger,
    )
