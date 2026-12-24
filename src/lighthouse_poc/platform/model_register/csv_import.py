"""The register by CSV file: template, check before import, import, export (MM9, MG-D7, docs/spec-model-management.md).

The file is read with the shared safe reader (``lighthouse_poc.csv_file``, MM13), so a file that is too large, not UTF-8,
not well formed, without the template's header or with a formula cell is refused whole. Each row is then checked with the
same rules as the form (``entry_from_form``) and gets an outcome: *add*, *update*, *unchanged*, *approval to confirm* or
*fault* with the reason in words. Nothing is written by the check; applying writes every row without a fault in one step.

What a file may do (MG-D7):

- ``status`` is ``proposed`` or ``allowed``. A row never rejects, withdraws or deletes, and models missing from the file
  stay as they are. An exported row may carry the entry's own status back: it is then *unchanged* when nothing else is.
- ``allowed`` says the model was approved before, and needs the approval's ``reference``. Imported by a council member
  (``model.register.decide``) the entry is allowed at once and the approval is recorded as a decision with source ``csv``;
  imported by anyone else it waits as an *approval to confirm* (status ``to_confirm``), which the council confirms (MM11).
  A council member's own proposal still waits: nobody decides on their own proposal (MG-D6).
- An edit of what the council agreed to sends an allowed entry back to *proposed*, as in the form (MG-D14).

A row is matched to an entry by provider, model and versions, compared without case and extra spaces. Dates are
``YYYY-MM-DD``; an empty cell, *Not announced* and *Not listed* mean unknown. ``platforms`` and ``uses`` are separated by
``;``. The export has the template's columns, so it can be imported again without a change.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, replace
from datetime import date, datetime
from typing import Any, Callable, Iterable, Sequence

from ...csv_file import FORMULA_START, CsvFileInvalid, CsvSpec, read_csv, write_csv
from ...exceptions import LighthouseError
from ..scd2 import change_time
from .register import ModelRegister, RegisterEntry, RegisterInvalid, _norm, entry_from_form

COLUMNS = (
    "provider",
    "model",
    "versions",
    "platforms",
    "type",
    "released_on",
    "retires_on",
    "status",
    "reference",
    "review_on",
    "uses",
    "conditions",
    "note",
)
MAX_BYTES, MAX_ROWS = 256 * 1024, 500
SPEC = CsvSpec(COLUMNS, MAX_BYTES, MAX_ROWS, rows_word="models")
UNKNOWN_DATES = ("not announced", "not listed")  # and an empty cell
FILE_STATUSES = ("proposed", "allowed")
TO_CONFIRM = "to_confirm"
DECIDED_AGAINST = ("rejected", "withdrawn")
ADD, UPDATE, UNCHANGED, CONFIRM, FAULT = "add", "update", "unchanged", "approval to confirm", "fault"
RATIONALE = "Approved before it was added to the register; recorded from a file with the approval's reference."
EXAMPLES = (
    # made-up providers and models: an exact version, a range, a major version and an embeddings model
    (
        "Example Labs",
        "Atlas",
        "4.6",
        "local;bedrock",
        "chat",
        "2026-03-02",
        "Not announced",
        "proposed",
        "",
        "2027-03-31",
        "app;judge",
        "",
        "An exact version",
    ),  # fmt: skip
    (
        "Example Labs",
        "Atlas",
        "4.7-4.9",
        "local",
        "chat",
        "2026-06-15",
        "2027-06-30",
        "proposed",
        "",
        "",
        "app",
        "",
        "A range: 4.7 up to and including 4.9",
    ),  # fmt: skip
    (
        "Sample AI",
        "Orion",
        "6.x",
        "",
        "chat",
        "",
        "",
        "allowed",
        "Council minutes 2026-11-04",
        "2027-05-31",
        "app",
        "Only for questions without personal data",
        "Every 6 version; approved before, with its reference",
    ),  # fmt: skip
    (
        "Sample AI",
        "Vector Embed",
        "",
        "",
        "embeddings",
        "2025-09-01",
        "Not listed",
        "proposed",
        "",
        "",
        "embedding",
        "",
        "An embeddings model without a version",
    ),  # fmt: skip
)


class RegisterFileInvalid(LighthouseError):
    """The whole file is refused (size, encoding, header, formula cell, too many rows). Nothing was read further."""

    def __init__(self, message: str, reason: str):
        super().__init__(message)
        self.reason = reason  # a short log-safe label, never file content
        self.notice_message = f"{message} Nothing was imported."


@dataclass
class RowResult:
    number: int  # the row's line in the file, the header being 1
    provider: str
    model: str
    versions: str
    outcome: str  # add | update | unchanged | approval to confirm | fault
    status: str | None = None  # the entry's status after the import
    fault: str | None = None  # why the row is skipped, in words
    register_id: str | None = None
    applied: str | None = None  # after applying: added | updated | unchanged | waits for confirmation | not imported
    entry: RegisterEntry | None = None  # what will be written
    decision: bool = False  # a council member's approval is recorded with it

    def as_dict(self) -> dict:
        return {
            "row": self.number,
            "provider": self.provider,
            "model": self.model,
            "versions": self.versions,
            "outcome": self.outcome,
            "status": self.status,
            "fault": self.fault,
            "register_id": self.register_id,
            "applied": self.applied,
        }


def summarize(results: Sequence[RowResult]) -> dict:
    count = lambda outcome: sum(1 for r in results if r.outcome == outcome)  # noqa: E731
    return {
        "rows": len(results),
        "add": count(ADD),
        "update": count(UPDATE),
        "unchanged": count(UNCHANGED),
        "to_confirm": count(CONFIRM),
        "faults": count(FAULT),
    }


def _date_cell(text: str) -> str:
    return "" if text.strip().casefold() in ("", *UNKNOWN_DATES) else text.strip()


def _unescape(text: str) -> str:
    """A cell the platform wrote with a ``'`` before a formula start (``safe_cell``) reads back as it was."""
    return text[1:] if text.startswith("'") and text[1:2] and text[1:2] in "".join(FORMULA_START) else text


def _split(text: str) -> list[str]:
    return [part.strip() for part in text.split(";") if part.strip()]


def read_register_file(data: bytes) -> list[tuple[int, dict[str, Any], str]]:
    """``(row number, the form's fields, the status cell)`` for every row, or :class:`RegisterFileInvalid`."""
    try:
        rows = read_csv(data, SPEC)
    except CsvFileInvalid as exc:
        raise RegisterFileInvalid(str(exc), exc.reason) from exc
    out = []
    for row in rows:
        cell = {name: _unescape(value).strip() for name, value in row.cells.items()}
        fields: dict[str, Any] = {
            "provider": cell["provider"],
            "model": cell["model"],
            "versions": cell["versions"],
            "platforms": _split(cell["platforms"]),
            "type": cell["type"].casefold(),
            "released_on": _date_cell(cell["released_on"]),
            "retires_on": _date_cell(cell["retires_on"]),
            "review_on": _date_cell(cell["review_on"]),
            "uses": [u.casefold() for u in _split(cell["uses"])],
            "reference": cell["reference"],
            "conditions": cell["conditions"],
            "note": cell["note"],
        }
        out.append((row.number, fields, cell["status"].casefold() or "proposed"))
    return out


def _words(fields: dict[str, str]) -> str:
    """The form's per-field messages as one sentence for a row."""
    return "; ".join(f"{name.replace('_', ' ')} {text}" for name, text in fields.items())


def _key(provider: str, model: str, versions: str) -> tuple[str, str, str]:
    return _norm(provider), _norm(model), _norm(versions)


class RegisterImport:
    """The outcome of every row of a file (``check``) and the statements that write them (``statements``)."""

    def __init__(
        self,
        entries: Iterable[RegisterEntry],
        actor: str,
        council: bool,
        new_id: Callable[[], str] | None = None,
        savers: Callable[[RegisterEntry], Iterable[str]] | None = None,
    ):
        self.entries = list(entries)
        self.actor = actor  # who imports: name or e-mail, as ``proposed_by`` holds it
        self.council = council  # may decide on register entries (model.register.decide in Platform Team)
        self._new_id = new_id or (lambda: "rg-" + uuid.uuid4().hex[:10])
        # who saved an entry since the council last decided on it (``savers_since_decision`` over its history); without
        # it, only the last person who saved it
        self._savers = savers or (lambda e: [e.proposed_by or ""])

    def check(self, rows: Sequence[tuple[int, dict[str, Any], str]]) -> list[RowResult]:
        by_key = {_key(e.provider, e.model, e.versions): e for e in self.entries}
        planned: dict[str, RegisterEntry] = {
            e.register_id: e for e in self.entries
        }  # the register as the file leaves it
        seen: dict[tuple[str, str, str], int] = {}
        results: list[RowResult] = []
        for number, fields, status in rows:
            result = RowResult(number, fields["provider"], fields["model"], fields["versions"], FAULT)
            results.append(result)
            key = _key(fields["provider"], fields["model"], fields["versions"])
            if key in seen and key[:2] != ("", ""):
                result.fault = f"the same model and versions are on row {seen[key]}"
                continue
            seen[key] = number
            current = by_key.get(key)
            if status not in FILE_STATUSES and not (current is not None and status == current.status):
                result.fault = (
                    f"status {status} cannot be set by a file: use proposed, or allowed with the approval's reference"
                )
                continue
            others = [e for rid, e in planned.items() if not current or rid != current.register_id]
            try:
                entry = entry_from_form(fields, current, others)
            except RegisterInvalid as exc:
                result.fault = _words(exc.fields)
                continue
            if current is None:
                entry = replace(entry, register_id=self._new_id())
            entry, decision, fault = self._status(entry, current, status, fields)
            if fault:
                result.fault = fault
                continue
            entry = replace(entry, proposed_by=self.actor)
            result.register_id, result.status, result.entry, result.decision = (
                entry.register_id,
                entry.status,
                entry,
                decision,
            )
            same = current is not None and replace(
                entry, proposed_by=current.proposed_by, valid_from=current.valid_from
            )
            if current is None:
                result.outcome = CONFIRM if entry.status == TO_CONFIRM else ADD
            elif same == current or (status == current.status and replace(same, status=current.status) == current):
                # nothing differs, or only the status the form's rule would give: an exported row read back as it was
                result.outcome, result.status, result.entry, result.decision = UNCHANGED, current.status, None, False
            elif current.status in DECIDED_AGAINST:
                # an older or edited export must not bring back what the council rejected or withdrew (review of #268)
                result.outcome, result.status, result.entry, result.decision = FAULT, None, None, False
                result.register_id = None
                result.fault = (
                    f"the model council {'rejected' if current.status == 'rejected' else 'withdrew'} this model: "
                    "a file does not propose it again; edit it in the app to propose it again"
                )
                continue
            else:
                result.outcome = CONFIRM if entry.status == TO_CONFIRM and current.status != TO_CONFIRM else UPDATE
            planned[entry.register_id] = entry
        return results

    def _status(
        self, entry: RegisterEntry, current: RegisterEntry | None, status: str, fields: dict[str, Any]
    ) -> tuple[RegisterEntry, bool, str | None]:
        """The entry's status after the row, whether an approval is recorded with it, or why the row cannot be used.

        ``allowed`` in a file counts as an earlier approval only for an entry the council has not decided on yet (new,
        proposed, an approval to confirm). For one it has decided on (allowed, rejected, withdrawn) the form's rule
        applies, so an edited or older export never allows again what the council agreed to otherwise (MG-D14)."""
        if status != "allowed" or (current is not None and current.status in ("allowed", *DECIDED_AGAINST)):
            return entry, False, None
        if not (entry.reference or "").strip():
            return entry, False, "an allowed row needs the approval's reference"
        # nobody decides on their own proposal (MG-D6): anyone who saved the entry since the council last decided on it
        own = current is not None and _norm(self.actor) in {_norm(p) for p in self._savers(current)}
        if self.council and not own:
            return replace(entry, status="allowed"), True, None
        return replace(entry, status=TO_CONFIRM), False, None

    def statements(
        self, register: ModelRegister, results: Sequence[RowResult], at: datetime | None = None
    ) -> list[str]:
        """Every row without a fault and with a change in at most three statements, whatever the number of rows: the
        approvals recorded first, so no entry is allowed without its decision; then every new version, written not yet
        current; then one switch that makes them all current at once. On Postgres they are one transaction; on a
        warehouse without transactions a failure before the switch leaves the register as it was (only versions nobody
        reads, and at most the decisions of approvals not yet written), and the same file can be imported again."""
        at = at or change_time()
        changed = [r for r in results if r.entry is not None and r.outcome not in (FAULT, UNCHANGED)]
        approved = [r.entry for r in changed if r.decision and r.entry is not None]
        out = [register.decisions_statement(approved, "allowed", RATIONALE, "csv", self.actor, at)] if approved else []
        return out + register.batch_statements([r.entry for r in changed if r.entry is not None], self.actor, at)


def savers_since_decision(history: Sequence[dict]) -> set[str]:
    """Everybody who saved an entry since the council last decided on it: its versions, newest first, up to the first one
    whose status is a decision (allowed, rejected, withdrawn). ``proposed_by`` is overwritten by every edit, so the last
    person alone would let a council member allow their own proposal once a colleague corrected its note (review of
    #268)."""
    found: set[str] = set()
    for version in history:
        if version.get("status") in ("allowed", *DECIDED_AGAINST):
            break
        found.add(version.get("proposed_by") or "")
    return found


def mark_applied(results: Sequence[RowResult]) -> None:
    for r in results:
        r.applied = {
            ADD: "added",
            UPDATE: "updated",
            UNCHANGED: "unchanged",
            CONFIRM: "waits for confirmation",
        }.get(r.outcome, "not imported")


def _day(value: date | None) -> str:
    return value.isoformat() if value else ""


def export_csv(entries: Iterable[RegisterEntry]) -> str:
    """Every entry in the template's columns, so the file can be imported again without a change."""
    rows = (
        (
            e.provider,
            e.model,
            e.versions,
            ";".join(e.platforms),
            e.type,
            _day(e.released_on),
            _day(e.retires_on),
            e.status,
            e.reference or "",
            _day(e.review_on),
            ";".join(e.uses),
            e.conditions or "",
            e.note or "",
        )
        for e in entries
    )
    return write_csv(COLUMNS, rows)


def template_csv() -> str:
    return write_csv(COLUMNS, EXAMPLES)


def result_csv(results: Sequence[RowResult]) -> str:
    return write_csv(
        ("row", "provider", "model", "versions", "outcome", "status", "reason"),
        (
            (r.number, r.provider, r.model, r.versions, r.applied or r.outcome, r.status or "", r.fault or "")
            for r in results
        ),
    )
