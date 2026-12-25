"""The model register: which models may be used (MM8, MG-D1, revision 0039).

The register says what is *allowed* (a provider's model or family, its versions, platforms and uses); the catalog
(ADR-041) holds the concrete models the platform calls and names its register entry. This module reads the register
through ``platform/live.py`` like the catalog, writes a new version of an entry (slowly changing: nothing is deleted),
and holds the rules of the form.

Status moves are the council's (MM11): a person here only proposes and edits. ``to_confirm`` is an approval made before
the model was added, imported from a file by someone who is not on the council (MM9, MG-D7): it waits for the council to
confirm it and is not allowed until then. An edit of what the council agreed to sends
an allowed entry back to *proposed*: what is enforced (provider, model, versions, platforms, type, uses) and also the
conditions and the review date, so nobody widens an approval, drops its conditions or keeps postponing its review. The
note, the approval reference and the release and retirement dates stay freely editable (decision of the Lead, #232).
"""

from __future__ import annotations

import json
import logging
import re
import uuid
from dataclasses import dataclass, replace
from datetime import date, datetime
from typing import Any, Callable, Iterable, Mapping

from ...exceptions import LighthouseError
from ..live import Live
from ..scd2 import Scd2Change, change_time
from .versions import VersionRule, VersionRuleInvalid

TABLE = "model_register"
TYPES = ("chat", "embeddings", "speech", "other")
STATUSES = ("proposed", "to_confirm", "allowed", "rejected", "withdrawn")  # to_confirm: an imported approval (MM9)
USES = ("app", "judge", "embedding")
USES_OF_TYPE = {
    "chat": ("app", "judge"),
    "embeddings": ("embedding",),
    "speech": (),
    "other": (),
}  # what Nebula can call
LIMITS = {
    "provider": 60,
    "model": 100,
    "versions": 40,
    "platform": 40,
    "conditions": 1000,
    "reference": 300,
    "note": 500,
}
FIELDS = (
    "provider",
    "model",
    "versions",
    "platforms",
    "type",
    "released_on",
    "retires_on",
    "uses",
    "conditions",
    "review_on",
    "reference",
    "note",
)
ENFORCED = ("provider", "model", "versions", "platforms", "type", "uses")  # checked when a model is called
# a change of any of these needs the council again: what is enforced, and what the council agreed to besides (not enforced)
COUNCIL_FIELDS = (*ENFORCED, "conditions", "review_on")
COLUMNS = [
    "register_id",
    "provider",
    "model",
    "versions",
    "platforms",
    "type",
    "released_on",
    "retires_on",
    "status",
    "uses",
    "conditions",
    "review_on",
    "reference",
    "note",
    "proposed_by",
    "valid_from",
    "valid_to",
    "is_current",
]
SELECT = ", ".join(c for c in COLUMNS if c not in ("valid_to", "is_current"))


class RegisterInvalid(LighthouseError):
    """The form has errors; ``fields`` maps each field to what is wrong with it."""

    def __init__(self, fields: dict[str, str]):
        super().__init__("; ".join(f"{k}: {v}" for k, v in fields.items()))
        self.fields = fields


@dataclass(frozen=True)
class RegisterEntry:
    """One current entry of the register."""

    register_id: str
    provider: str
    model: str
    versions: str = ""
    platforms: tuple[str, ...] = ()
    type: str = "chat"
    released_on: date | None = None
    retires_on: date | None = None
    status: str = "proposed"
    uses: tuple[str, ...] = ()
    conditions: str | None = None
    review_on: date | None = None
    reference: str | None = None
    note: str | None = None
    proposed_by: str | None = None
    valid_from: str | None = None

    @property
    def rule(self) -> VersionRule:
        return VersionRule.parse(self.versions)

    def label(self) -> str:
        return f"{self.provider} {self.model}" + (f" {self.versions}" if self.versions else "")

    def as_dict(self, today: date | None = None) -> dict[str, Any]:
        day = today or date.today()
        iso = lambda d: d.isoformat() if d else None  # noqa: E731
        return {
            "register_id": self.register_id,
            "provider": self.provider,
            "model": self.model,
            "versions": self.versions,
            "platforms": list(self.platforms),
            "type": self.type,
            "released_on": iso(self.released_on),
            "retires_on": iso(self.retires_on),
            "status": self.status,
            "uses": list(self.uses),
            "conditions": self.conditions,
            "review_on": iso(self.review_on),
            "review_overdue": bool(self.review_on and self.review_on < day and self.status == "allowed"),
            "reference": self.reference,
            "note": self.note,
            "proposed_by": self.proposed_by,
            "valid_from": self.valid_from,
        }


def _day(value: Any) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


def _list(value: Any) -> tuple[str, ...]:
    """An array as the dialects return it: a list, or its text."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            value = value.strip("{}[]").replace('"', "").split(",")
    return tuple(str(v).strip() for v in (value if value is not None else ()) if str(v).strip())


def entry_from_row(row: Mapping[str, Any]) -> RegisterEntry:
    return RegisterEntry(
        register_id=row["register_id"],
        provider=row["provider"],
        model=row["model"],
        versions=row.get("versions") or "",
        platforms=_list(row.get("platforms")),
        type=row.get("type") or "chat",
        released_on=_day(row.get("released_on")),
        retires_on=_day(row.get("retires_on")),
        status=row.get("status") or "proposed",
        uses=_list(row.get("uses")),
        conditions=row.get("conditions"),
        review_on=_day(row.get("review_on")),
        reference=row.get("reference"),
        note=row.get("note"),
        proposed_by=row.get("proposed_by"),
        valid_from=str(row["valid_from"]) if row.get("valid_from") else None,
    )


def _norm(text: str) -> str:
    return " ".join(str(text or "").split()).casefold()


class ModelRegister(Live):
    """The current entries by ID, read from the platform table with a time to live. ``get()`` is None until the table has
    been read once: the policy tells *cannot tell* from *nothing in the register*."""

    def __init__(
        self,
        query: Callable[[str], list[dict]],
        table: Callable[[str], str],
        dialect: Any,
        logger: logging.Logger,
        **options: Any,
    ):
        self._query, self._table, self._dialect = query, table, dialect
        super().__init__(self._load, None, logger, TABLE, **options)

    def _load(self) -> dict[str, RegisterEntry]:
        rows = self._query(f"SELECT {SELECT} FROM {self._table(TABLE)} WHERE is_current = TRUE")
        return {e.register_id: e for e in map(entry_from_row, rows)}

    def entries(self) -> list[RegisterEntry]:
        found = self.get() or {}
        return sorted(found.values(), key=lambda e: (_norm(e.provider), _norm(e.model), e.rule.low, e.versions))

    def history(self, register_id: str) -> list[dict]:
        """Every version of one entry that became current, newest first. Read now, never from the cache: a failed read
        raises. A version that never became current (not current and never closed) is left out: on a warehouse, without
        transactions, a file import that failed before its switch leaves such rows behind (X-134)."""
        return self.histories([register_id]).get(register_id, [])

    def histories(self, register_ids: Iterable[str]) -> dict[str, list[dict]]:
        """The history of many entries in one read (the council confirms many approvals at once, MM11), by ID."""
        ids = sorted(set(register_ids))
        if not ids:
            return {}
        q = self._dialect.literal
        rows = self._query(
            f"SELECT {SELECT}, valid_to FROM {self._table(TABLE)} WHERE register_id IN ({', '.join(q(i) for i in ids)}) "
            "AND (is_current = TRUE OR valid_to IS NOT NULL) ORDER BY register_id, valid_from DESC"
        )
        found: dict[str, list[dict]] = {}
        for r in rows:
            found.setdefault(r["register_id"], []).append(
                {**entry_from_row(r).as_dict(), "valid_to": str(r["valid_to"]) if r.get("valid_to") else None}
            )
        return found

    def decisions(self, register_id: str | None = None) -> list[dict]:
        """The decisions on one entry, or on every entry when ``register_id`` is None (the council's records, MM11),
        newest first. Read now. Every reader of decisions goes through here, so a rule about which to show is in one
        place (X-139)."""
        q = self._dialect.literal
        where = f" WHERE register_id = {q(register_id)}" if register_id is not None else ""
        rows = self._query(
            "SELECT decision_id, register_id, decision, uses, conditions, rationale, reference, review_on, assessment_id, "
            f"source, decided_by, decided_at FROM {self._table('model_decision')}{where} "
            "ORDER BY decided_at DESC, decision_id"
        )
        return [
            {
                **{
                    k: r.get(k)
                    for k in (
                        "decision_id",
                        "register_id",
                        "decision",
                        "conditions",
                        "rationale",
                        "reference",
                        "source",
                        "decided_by",
                    )
                },
                "uses": list(_list(r.get("uses"))),
                "review_on": str(r["review_on"])[:10] if r.get("review_on") else None,
                "decided_at": str(r["decided_at"]) if r.get("decided_at") else None,
            }
            for r in rows
        ]

    def decisions_statement(
        self,
        entries: list[RegisterEntry],
        decision: str,
        rationale: str,
        source: str,
        actor: str,
        at: datetime | None = None,
    ) -> str:
        """Decisions on entries, one row each, in one statement; written once and never changed (``model_decision``):
        what was decided, on which uses, with its conditions, reference and review date, by whom and from where
        (``app`` or ``csv``)."""
        at, q = at or change_time(), self._dialect.literal
        names = ("decision_id", "register_id", "decision", "uses", "conditions", "rationale", "reference", "review_on",
                 "assessment_id", "source", "decided_by", "decided_at")  # fmt: skip
        rows = [
            (
                "dc-" + uuid.uuid4().hex[:12],
                e.register_id,
                decision,
                list(e.uses),
                e.conditions,
                rationale,
                e.reference,
                e.review_on,
                None,
                source,
                actor[:200],
                at,
            )
            for e in entries
        ]
        values = ",\n".join("(" + ", ".join(q(v) for v in row) + ")" for row in rows)
        return f"INSERT INTO {self._table('model_decision')} ({', '.join(names)}) VALUES\n{values}"

    def batch_statements(self, entries: list[RegisterEntry], actor: str, at: datetime | None = None) -> list[str]:
        """The next version of many entries (or their first) in two statements, whatever their number: every new row,
        written not yet current; then one switch that makes them current and closes the rows before them (MM9, review of
        #268: one statement per row was slow on a warehouse and, without transactions there, not one step)."""
        if not entries:
            return []
        at, q = at or change_time(), self._dialect.literal
        table, stamp = self._table(TABLE), q(at)
        rows = []
        for e in entries:
            cells = {
                "register_id": e.register_id,
                "provider": e.provider,
                "model": e.model,
                "versions": e.versions or None,
                "platforms": list(e.platforms),
                "type": e.type,
                "released_on": e.released_on,
                "retires_on": e.retires_on,
                "status": e.status,
                "uses": list(e.uses),
                "conditions": e.conditions,
                "review_on": e.review_on,
                "reference": e.reference,
                "note": e.note,
                "proposed_by": actor[:200],
                "valid_from": at,
                "valid_to": None,
                "is_current": False,
            }
            rows.append("(" + ", ".join(q(cells[c]) for c in COLUMNS) + ")")
        ids = ", ".join(q(e.register_id) for e in entries)
        write = f"INSERT INTO {table} ({', '.join(COLUMNS)}) VALUES\n" + ",\n".join(rows)
        switch = (
            f"UPDATE {table} t SET is_current = CASE WHEN t.valid_from = {stamp} THEN TRUE ELSE FALSE END, "
            f"valid_to = CASE WHEN t.valid_from = {stamp} THEN NULL ELSE {stamp} END\n"
            f"WHERE t.register_id IN ({ids}) AND (t.is_current = TRUE OR t.valid_from = {stamp}) "
            f"AND EXISTS (SELECT 1 FROM {table} n WHERE n.register_id = t.register_id AND n.valid_from = {stamp})"
        )
        return [write, switch]

    def statements(self, entry: RegisterEntry, actor: str, at: datetime | None = None) -> list[str]:
        """The entry's next version (or its first). Re-runnable: without a current row the copy writes nothing."""
        at, q = at or change_time(), self._dialect.literal
        table = self._table(TABLE)
        values = {
            "provider": entry.provider,
            "model": entry.model,
            "versions": entry.versions or None,
            "platforms": list(entry.platforms),
            "type": entry.type,
            "released_on": entry.released_on,
            "retires_on": entry.retires_on,
            "status": entry.status,
            "uses": list(entry.uses),
            "conditions": entry.conditions,
            "review_on": entry.review_on,
            "reference": entry.reference,
            "note": entry.note,
            "proposed_by": actor[:200],
        }
        first = {"register_id": entry.register_id, "valid_from": at, "valid_to": None, "is_current": True, **values}
        typed = {"released_on": "DATE", "retires_on": "DATE", "review_on": "DATE", "valid_to": "TIMESTAMP"}
        cells = ", ".join(
            f"CAST(NULL AS {typed[c]})" if first[c] is None and c in typed else q(first[c]) for c in COLUMNS
        )
        change = Scd2Change(table, {"register_id": entry.register_id}, COLUMNS, q)
        return [
            *change.statements(values, at),
            f"INSERT INTO {table} ({', '.join(COLUMNS)})\nSELECT {cells}\n"
            f"WHERE NOT EXISTS (SELECT 1 FROM {table} WHERE register_id = {q(entry.register_id)} AND is_current = TRUE)",
        ]


# ------------------------------------------------------------------ the form
def _control(value: str) -> bool:
    return any(ord(c) < 32 and c not in "\n\t" for c in value)


def _date_field(raw: Mapping[str, Any], name: str, errors: dict[str, str]) -> date | None:
    given = str(raw.get(name) or "").strip()
    if not given:
        return None
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", given):
        errors[name] = "must be a date, such as 2027-03-31"
        return None
    try:
        return date.fromisoformat(given)
    except ValueError:
        errors[name] = "must be a real date, such as 2027-03-31"
        return None


def entry_from_form(
    raw: Mapping[str, Any], current: RegisterEntry | None, entries: Iterable[RegisterEntry]
) -> RegisterEntry:
    """The entry a form asks for (``current``: the one being edited, None for a new one), or :class:`RegisterInvalid`
    naming what is wrong with each field. The status is never taken from the form: a new entry is *proposed*, and an edit
    keeps the status unless it changes what the council agreed to (``COUNCIL_FIELDS``: what is enforced, the conditions
    and the review date; then *proposed* again). The note, the approval reference and the release and retirement dates
    are free. The ID and who saved it come from the caller."""
    errors: dict[str, str] = {}
    unknown = sorted(set(raw) - set(FIELDS))
    errors.update({name: "is not part of a register entry" for name in unknown})
    text = lambda name: str(raw.get(name) or "").strip()  # noqa: E731
    provider, model = " ".join(text("provider").split()), " ".join(text("model").split())
    for name, value in (("provider", provider), ("model", model)):
        if not value:
            errors[name] = "is required"
        elif len(value) > LIMITS[name] or _control(value):
            errors[name] = f"can have at most {LIMITS[name]} characters, without control characters"
    kind = text("type") or "chat"
    if kind not in TYPES:
        errors["type"] = "must be one of " + ", ".join(TYPES)
    rule = VersionRule(kind="none")
    versions = " ".join(text("versions").split())
    if len(versions) > LIMITS["versions"]:
        errors["versions"] = f"can have at most {LIMITS['versions']} characters"
    else:
        try:
            rule = VersionRule.parse(versions)
        except VersionRuleInvalid as exc:
            errors["versions"] = str(exc).split(": ", 1)[-1]
    platforms = raw.get("platforms") or ()
    if isinstance(platforms, str):
        platforms = platforms.split(",")
    if not isinstance(platforms, (list, tuple)):
        errors["platforms"] = "must be a list"
        platforms = ()
    cleaned: list[str] = []
    for item in platforms:
        name = " ".join(str(item).split())
        if not name:
            continue
        if len(name) > LIMITS["platform"] or _control(name) or ";" in name:
            # ; separates the platforms of a row in the register's file (MM9)
            errors["platforms"] = (
                f"each can have at most {LIMITS['platform']} characters, without control characters or semicolons"
            )
        elif _norm(name) not in {_norm(p) for p in cleaned}:
            cleaned.append(name)
    uses = raw.get("uses") or ()
    if not isinstance(uses, (list, tuple)) or set(uses) - set(USES):
        errors["uses"] = "must be some of " + ", ".join(USES)
        uses = ()
    uses = tuple(u for u in USES if u in uses)
    if kind in USES_OF_TYPE and "uses" not in errors:
        allowed = USES_OF_TYPE[kind]
        if not allowed and uses:
            errors["uses"] = f"must be empty: Nebula does not call {kind} models"
        elif allowed and not uses:
            errors["uses"] = "needs at least one use: " + " or ".join(allowed)
        elif set(uses) - set(allowed):
            errors["uses"] = f"cannot include {', '.join(sorted(set(uses) - set(allowed)))} for a {kind} model"
    released, retires, review = (_date_field(raw, n, errors) for n in ("released_on", "retires_on", "review_on"))
    if released and retires and retires < released and "retires_on" not in errors:
        errors["retires_on"] = "cannot be before the release date"
    other: dict[str, str | None] = {}
    for name in ("conditions", "reference", "note"):
        value = text(name)
        if len(value) > LIMITS[name] or _control(value):
            errors[name] = f"can have at most {LIMITS[name]} characters, without control characters"
        other[name] = value or None
    if not errors:
        mine = current.register_id if current else None
        for entry in entries:
            if (
                entry.register_id == mine
                or _norm(entry.provider) != _norm(provider)
                or _norm(entry.model) != _norm(model)
            ):
                continue
            if _norm(entry.versions) == _norm(versions):
                errors["model"] = f"is already in the register with these versions ({entry.label()})"
                break
            if entry.rule.overlaps(rule):
                errors["versions"] = f"overlap the versions of another entry of this model ({entry.versions or 'none'})"
                break
    if errors:
        raise RegisterInvalid(errors)
    entry = RegisterEntry(
        register_id=current.register_id if current else "rg-" + uuid.uuid4().hex[:10],
        provider=provider,
        model=model,
        versions=versions,
        platforms=tuple(cleaned),
        type=kind,
        released_on=released,
        retires_on=retires,
        status="proposed",
        uses=uses,
        conditions=other["conditions"],
        review_on=review,
        reference=other["reference"],
        note=other["note"],
    )
    if current is None:
        return entry
    changed_council = any(
        _norm(str(getattr(current, f) if f not in ("platforms", "uses") else ",".join(sorted(getattr(current, f)))))
        != _norm(str(getattr(entry, f) if f not in ("platforms", "uses") else ",".join(sorted(getattr(entry, f)))))
        for f in COUNCIL_FIELDS
    )
    status = current.status
    if status in ("rejected", "withdrawn") or (status in ("allowed", "to_confirm") and changed_council):
        status = "proposed"
    return replace(entry, status=status)
