"""Lifecycle notices of models: a provider announced that a model is deprecated or ends (MM1, revision 0038).

A platform administrator records the announcement once; everyone who sees the Catalog sees it. A notice is information:
nothing here retires a model, also not when its cutoff has passed. It is read through the profile like the catalog
(``profile.notices``, :mod:`lighthouse_poc.platform.live`), so a save applies within seconds in every copy of the app.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Callable, Iterable, Mapping
from urllib.parse import urlsplit

from .live import Live
from .model_admin import IN_USE, KEY, RETIRED, ModelInvalid
from .model_catalog import ModelEntry
from .scd2 import Scd2Change, change_time

TABLE = "model_notice"
DEPRECATED, RETIRING = "deprecated", "retiring"
KINDS = (DEPRECATED, RETIRING)
LIMITS = {"source": 300, "note": 500}
COLUMNS = [
    "model_key",
    "kind",
    "cutoff_on",
    "replacement_key",
    "source",
    "note",
    "edited_by",
    "valid_from",
    "valid_to",
    "is_current",
]
# a text that looks like an address (scheme:rest without a space, scheme://, or a scheme browsers act on) must be https
_ADDRESS_LIKE = re.compile(
    r"^[A-Za-z][A-Za-z0-9+.\-]*:\S*$|^[A-Za-z][A-Za-z0-9+.\-]*://|^(?:javascript|data|vbscript|file|blob):", re.I
)


@dataclass(frozen=True)
class Notice:
    """The announcement in force for one model."""

    model_key: str
    kind: str
    cutoff_on: date | None = None
    replacement_key: str | None = None
    source: str | None = None
    note: str | None = None
    edited_by: str | None = None
    valid_from: str | None = None

    def ended(self, today: date | None = None) -> bool:
        """A retiring notice whose cutoff has passed. The model is shown as ended; it is not retired by this."""
        return self.kind == RETIRING and self.cutoff_on is not None and self.cutoff_on < (today or date.today())

    def as_dict(self, today: date | None = None) -> dict[str, Any]:
        day = today or date.today()
        return {
            "kind": self.kind,
            "cutoff_on": self.cutoff_on.isoformat() if self.cutoff_on else None,
            "days_left": (self.cutoff_on - day).days if self.cutoff_on else None,
            "ended": self.ended(day),
            "replacement_key": self.replacement_key,
            "source": self.source,
            "note": self.note,
            "edited_by": self.edited_by,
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


class ModelNotices(Live):
    """The notices in force, by model key, read from the platform table with a time to live."""

    def __init__(
        self,
        query: Callable[[str], list[dict]],
        table: Callable[[str], str],
        dialect: Any,
        logger: logging.Logger,
        **options: Any,
    ):
        self._query, self._table, self._dialect = query, table, dialect
        super().__init__(self._load, {}, logger, TABLE, **options)

    def _load(self) -> dict[str, Notice]:
        rows = self._query(
            "SELECT model_key, kind, cutoff_on, replacement_key, source, note, edited_by, valid_from "
            f"FROM {self._table(TABLE)} WHERE is_current = TRUE"
        )
        return {
            r["model_key"]: Notice(
                r["model_key"],
                r["kind"],
                _day(r["cutoff_on"]),
                r["replacement_key"],
                r["source"],
                r["note"],
                r["edited_by"],
                str(r["valid_from"]),
            )
            for r in rows
        }

    def in_force(self, retired: Iterable[str] = ()) -> int:
        """KPI: notices in force. A notice on a model that is retired (nothing uses it any more) is not counted."""
        gone = set(retired)
        return sum(1 for key in self.get() if key not in gone)

    def statements(self, notice: Notice, actor: str, at: datetime | None = None) -> list[str]:
        """The model's next notice (or its first). Re-runnable: without a current row the copy writes nothing."""
        at, q = at or change_time(), self._dialect.literal
        table = self._table(TABLE)
        values = {
            "kind": notice.kind,
            "cutoff_on": notice.cutoff_on,
            "replacement_key": notice.replacement_key,
            "source": notice.source,
            "note": notice.note,
            "edited_by": actor[:200],
        }
        first = {"model_key": notice.model_key, "valid_from": at, "valid_to": None, "is_current": True, **values}
        typed = {"cutoff_on": "DATE", "valid_to": "TIMESTAMP"}  # a SELECT without a table gives NULL no type
        cells = ", ".join(
            f"CAST(NULL AS {typed[c]})" if first[c] is None and c in typed else q(first[c]) for c in COLUMNS
        )
        change = Scd2Change(table, {"model_key": notice.model_key}, COLUMNS, q)
        return [
            *change.statements(values, at),
            f"INSERT INTO {table} ({', '.join(COLUMNS)})\nSELECT {cells}\n"
            f"WHERE NOT EXISTS (SELECT 1 FROM {table} WHERE model_key = {q(notice.model_key)} AND is_current = TRUE)",
        ]

    def withdraw_statements(self, key: str, at: datetime | None = None) -> list[str]:
        """Close the current row; the history stays."""
        at, q = at or change_time(), self._dialect.literal
        return [
            f"UPDATE {self._table(TABLE)} SET is_current = FALSE, valid_to = {q(at)} "
            f"WHERE model_key = {q(key)} AND is_current = TRUE"
        ]


def same_family(model: ModelEntry, judge: ModelEntry | None) -> bool:
    """Both families are known and equal. Unknown families are not compared: nothing says they are the same."""
    return judge is not None and bool(model.family) and model.family == judge.family


def _address_error(value: str) -> str | None:
    """Text is fine; anything that looks like an address must be https, so a link in the page can never run code."""
    if not _ADDRESS_LIKE.match(value):
        return None
    parts = urlsplit(value)
    if parts.scheme.lower() != "https" or not parts.netloc or any(c.isspace() for c in value):
        return "must be text or an address that starts with https:// (to write a label such as Ticket: 4711 as text, put a space after the colon)"
    return None


def notice_from_form(
    raw: Mapping[str, Any],
    key: str,
    entries: Iterable[ModelEntry],
    notices: Mapping[str, Notice],
    judge_model: str | None = None,
) -> Notice:
    """The notice a form asks for, or :class:`ModelInvalid` naming what is wrong with each field.

    ``replacement_key`` follows MM-D9 as far as this item can know: a model of the catalog, of the same type, not retired,
    approved or a candidate, not the model itself, not itself ending, and, for a model that answers (role ``app``), not of
    the family of ``judge_model`` (ADR-003: a judge scores another family's answers). Which judge scores which evaluation
    is known only when an upgrade starts (MM3), which checks it again; the register's rule (MG-D3) waits for MM8."""
    errors: dict[str, str] = {}
    known = {e.key: e for e in entries}
    text = lambda name: str(raw.get(name) or "").strip() or None
    unknown = sorted(set(raw) - {"kind", "cutoff_on", "replacement_key", "source", "note"})
    errors.update({name: "is not part of a notice" for name in unknown})
    kind = text("kind")
    if (model := known.get(key)) is not None and model.status == RETIRED and key not in notices:
        errors["kind"] = (
            "cannot be recorded for a retired model; a notice that exists can still be changed or withdrawn"
        )
    elif kind not in KINDS:
        errors["kind"] = "must be deprecated or retiring"
    cutoff = None
    if (given := text("cutoff_on")) is not None:
        try:
            cutoff = date.fromisoformat(given) if re.fullmatch(r"\d{4}-\d{2}-\d{2}", given) else None
        except ValueError:
            cutoff = None
        if cutoff is None:
            errors["cutoff_on"] = "must be a date, such as 2027-03-31"
    elif kind == RETIRING:
        errors["cutoff_on"] = "is required when the model ends"
    replacement = text("replacement_key")
    if replacement is not None:
        model, other = known.get(key), known.get(replacement)
        if not KEY.fullmatch(replacement) or other is None:
            errors["replacement_key"] = "must be a model of the catalog"
        elif replacement == key:
            errors["replacement_key"] = "cannot be the model itself"
        elif other.status == RETIRED or other.status not in IN_USE:
            errors["replacement_key"] = "must be approved or a candidate, and not retired"
        elif model is not None and other.task != model.task:
            errors["replacement_key"] = f"must be a {model.task} model, like {key}"
        elif (
            notices.get(replacement) is not None
        ):  # deprecated or retiring: nobody moves to a model they must leave again
            errors["replacement_key"] = (
                "has a notice of its own (deprecated or ending), so it cannot take the place of this model"
            )
        elif model is not None and "app" in model.roles and same_family(other, known.get(judge_model or "")):
            errors["replacement_key"] = (
                f"is of the family of the judge ({other.family}); a judge must not score its own family's answers"
            )
    for name, limit in LIMITS.items():
        value = text(name) or ""
        if len(value) > limit or any(ord(c) < 32 and c not in "\n\t" for c in value):
            errors[name] = f"can have at most {limit} characters, without control characters"
    source = text("source")
    if "source" not in errors and source and (wrong := _address_error(source)):
        errors["source"] = wrong
    if errors:
        raise ModelInvalid(errors)
    return Notice(key, str(kind), cutoff, replacement, source, text("note"))
