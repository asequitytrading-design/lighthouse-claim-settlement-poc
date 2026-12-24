"""Bulk onboarding of people from a CSV file (item UM3, ``docs/spec-user-org-management.md``).

``PeopleFile.parse`` turns the uploaded bytes into rows, or refuses the whole file (size, encoding, header, formula
cells). ``OnboardingPlan`` then gives every row an outcome without writing (the preview) and applies the rows without a
fault one by one through ``AccessAdmin.add_person``, which checks each again. Nothing is kept on disk. A person is
never given an organization or a platform role by a file: the rows join the organization the upload was made for.
Logs and the audit carry counts only, never e-mail addresses or names.
"""

from __future__ import annotations

import csv
import io
import json
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Sequence

from ..logging_config import get_logger
from .admin import PLATFORM_PEOPLE_ROLES, AccessAdmin
from .errors import AccessError, BindingChangeRefused, PermissionDenied
from .model import Principal
from .people import EmailTaken, PersonInOtherOrg, PersonInvalid, email_key
from .store import Organization

LOG = get_logger("lighthouse_poc.access.onboarding")

MAX_BYTES, MAX_ROWS = 256 * 1024, 500
ROW_EVENT = "person.import.row"  # one audit event per row of a people-import job (Q9, ADR-052)
COLUMNS = ("email", "display_name", "roles")
UPLOADS_PER_HOUR = 10
FORMULA_START = ("=", "+", "-", "@", "\t", "\r")
EXAMPLES = (
    ("jane.doe@example.com", "Jane Doe", "developer"),
    ("sam.lee@example.com", "Sam Lee", "developer;reviewer"),
    ("alex.kim@example.com", "Alex Kim", "viewer"),
)

# the outcome of a row: what will happen, or what is wrong with it
ADD, UPDATE, UNCHANGED, FAULT = "add", "update roles", "unchanged", "fault"
APPLIED = {ADD: "added", UPDATE: "roles added", UNCHANGED: "unchanged"}


class PeopleFileInvalid(AccessError):
    """The whole file is refused (size, encoding, header, formula cell, too many rows). Nothing was read further."""

    rule = "people_file_invalid"

    def __init__(self, message: str, reason: str):
        super().__init__(message)
        self.reason = reason  # a short log-safe label, never file content
        self.notice_message = f"{message} Nothing was added."


class ImportRateLimited(AccessError):
    """An administrator uploaded more than ``UPLOADS_PER_HOUR`` files in an hour."""

    rule = "import_rate_limited"


@dataclass(frozen=True)
class FileRow:
    number: int  # the row's line in the file, the header being 1
    email: str
    display_name: str
    roles: tuple[str, ...]


@dataclass
class RowResult:
    number: int
    email: str
    display_name: str
    roles: str
    outcome: str  # add | update roles | unchanged | fault
    fault: str | None = None  # why a fault row is skipped, in words
    applied: str | None = None  # after applying: added | roles added | unchanged | not added

    def as_dict(self) -> dict:
        return {
            "row": self.number,
            "email": self.email,
            "display_name": self.display_name,
            "roles": self.roles,
            "outcome": self.outcome,
            "fault": self.fault,
            "applied": self.applied,
        }


@dataclass
class Summary:
    rows: int = 0
    add: int = 0
    update: int = 0
    unchanged: int = 0
    faults: int = 0

    def as_dict(self) -> dict:
        return {
            "rows": self.rows,
            "add": self.add,
            "update": self.update,
            "unchanged": self.unchanged,
            "faults": self.faults,
        }


def summarize(results: Sequence[RowResult]) -> Summary:
    out = Summary(rows=len(results))
    for r in results:
        if r.outcome == FAULT:
            out.faults += 1
        elif r.outcome == ADD:
            out.add += 1
        elif r.outcome == UPDATE:
            out.update += 1
        else:
            out.unchanged += 1
    return out


def template_csv(roles: Sequence[str]) -> str:
    """The template: the header and three example rows (made-up people at ``example.com``)."""
    allowed = list(roles)
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(COLUMNS)
    for email, name, row_roles in EXAMPLES:
        wanted = [r for r in row_roles.split(";") if r in allowed] or allowed[:1]
        writer.writerow((email, name, ";".join(wanted)))
    return out.getvalue()


def safe_cell(value: str) -> str:
    """A cell as written back by the platform: a leading ``= + - @``, tab or carriage return would be run as a formula
    by a spreadsheet, so a ``'`` goes in front of it."""
    return "'" + value if value.startswith(FORMULA_START) else value


def rows_of_import(store, request_id: str, org_id: str) -> list[RowResult]:
    """A people-import job's rows as recorded in the audit (Q9): the person's e-mail and name from the platform's
    principals (never kept with the job), a row that was not added by its number and reason only."""
    rows = []
    for event in store.audit_of_request(request_id, ROW_EVENT):
        if event.get("org_id") != org_id:
            continue
        found = json.loads(event.get("reason") or "{}")
        person = store.get_principal(event["target_id"]) if event.get("target_type") == "principal" else None
        rows.append(
            RowResult(
                int(found.get("row") or 0),
                (person.email or "") if person else "",
                (person.display_name or "") if person else "",
                found.get("roles") or "",
                FAULT if found.get("applied") == "not added" else (found.get("applied") or ""),
                found.get("fault"),
                found.get("applied"),
            )
        )
    return sorted(rows, key=lambda r: r.number)


def result_csv(results: Sequence[RowResult]) -> str:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(("row", "email", "display_name", "roles", "outcome", "reason"))
    for r in results:
        outcome = r.applied or ("not added" if r.outcome == FAULT else r.outcome)
        writer.writerow([r.number, *(safe_cell(c) for c in (r.email, r.display_name, r.roles, outcome, r.fault or ""))])
    return out.getvalue()


class PeopleFile:
    """The rows of an uploaded file."""

    @staticmethod
    def parse(data: bytes) -> list[FileRow]:
        if len(data) > MAX_BYTES:
            raise PeopleFileInvalid(f"The file is larger than {MAX_BYTES // 1024} KB.", "too_large")
        try:
            text = data.decode("utf-8-sig")  # a byte order mark is accepted
        except UnicodeDecodeError:
            raise PeopleFileInvalid("The file is not UTF-8 text. Save it as CSV UTF-8.", "not_utf8") from None
        if "\x00" in text:
            raise PeopleFileInvalid("The file is not a CSV text file.", "binary")
        try:
            lines = list(csv.reader(io.StringIO(text, newline=""), strict=True))
        except csv.Error:
            raise PeopleFileInvalid("The file is not a well-formed CSV file.", "malformed") from None
        if not lines:
            raise PeopleFileInvalid("The file is empty.", "empty")
        header = [c.strip().lower() for c in lines[0]]
        if sorted(header) != sorted(COLUMNS):
            raise PeopleFileInvalid(
                f"The first row must name the columns {', '.join(COLUMNS)}, as in the template.", "header"
            )
        at = {name: header.index(name) for name in COLUMNS}
        body = [(n, row) for n, row in enumerate(lines[1:], start=2) if any(c.strip() for c in row)]
        if not body:
            raise PeopleFileInvalid("The file has no people in it.", "no_rows")
        if len(body) > MAX_ROWS:
            raise PeopleFileInvalid(
                f"The file has more than {MAX_ROWS} people. Split it into smaller files.", "too_many_rows"
            )
        rows: list[FileRow] = []
        for number, row in body:
            if len(row) != len(COLUMNS):
                raise PeopleFileInvalid(f"Row {number} does not have {len(COLUMNS)} columns.", "columns")
            if any(cell.startswith(FORMULA_START) for cell in row):
                raise PeopleFileInvalid(
                    f"Row {number} has a cell that starts with = + - @ or a tab, which a spreadsheet "
                    "would run as a formula.",
                    "formula",
                )
            roles = tuple(r.strip() for r in row[at["roles"]].split(";") if r.strip())
            rows.append(FileRow(number, row[at["email"]].strip(), row[at["display_name"]].strip(), roles))
        return rows


def _fault_of(exc: Exception) -> str:
    """The words for a refusal of one row."""
    if isinstance(exc, PersonInOtherOrg):
        return "in another organization"
    if isinstance(exc, EmailTaken):
        return "added by somebody else just now"
    if isinstance(exc, PersonInvalid):
        return "invalid email" if "e-mail" in str(exc) else "invalid name"
    if isinstance(exc, BindingChangeRefused):
        return {
            "self_change": "would change your own roles",
            "unknown_role": "unknown role",
            "not_grantable": "platform role",
            "no_role": "no role",
        }.get(exc.rule, "role not allowed")
    if isinstance(exc, PermissionDenied):
        return "managed by a superadmin" if exc.decision.rule == "platform_person" else "role not allowed"
    return "not allowed"


class OnboardingPlan:
    """The outcome of every row of a file, with the same checks as adding one person, and the application of the rows."""

    def __init__(self, admin: AccessAdmin):
        self.admin = admin

    def check(self, actor: Principal, org: Organization, rows: Sequence[FileRow]) -> list[RowResult]:
        """The preview: nothing is written. Raises when the actor may not manage this organization's people at all."""
        self.admin.people_manager(actor, org)
        seen: set[str] = set()
        results: list[RowResult] = []
        for row in rows:
            result = RowResult(row.number, row.email, row.display_name, ";".join(row.roles), FAULT)
            key = email_key(row.email)
            if key and key in seen:
                result.fault = "duplicate in file"
            else:
                try:
                    if any(r in PLATFORM_PEOPLE_ROLES for r in row.roles):
                        raise BindingChangeRefused("not_grantable", "platform roles are not given by a file")
                    result.outcome = self.admin.plan_person(actor, org, row.email, row.display_name, row.roles)
                except (AccessError, PermissionDenied) as exc:
                    result.fault = _fault_of(exc)
            if key:
                seen.add(key)
            results.append(result)
        return results

    def apply(
        self, actor: Principal, org: Organization, rows: Sequence[FileRow], request_id: str | None = None
    ) -> list[RowResult]:
        """Adds every row without a fault, each checked again; a row that fails now is reported, the others go on.
        ``request_id`` (a people-import job, Q9): each row's outcome is also written to the audit under it, the person
        by principal ID and never an e-mail (ADR-052), so the import's result can be read later (``rows_of_import``)."""
        by_number = {row.number: row for row in rows}
        results = self.check(actor, org, rows)
        people: dict[int, str] = {}
        for result in results:
            if result.outcome == FAULT:
                result.applied = "not added"
                continue
            row = by_number[result.number]
            if result.outcome == UNCHANGED:
                result.applied = "unchanged"
                found = self.admin.store.find_by_email(row.email) if request_id else []
                if found:
                    people[result.number] = found[0].principal_id
                continue
            try:
                change = self.admin.add_person(actor, org.org_id, row.email, row.display_name, row.roles)
            except (AccessError, PermissionDenied) as exc:
                result.outcome, result.fault, result.applied = FAULT, _fault_of(exc), "not added"
                continue
            people[result.number] = change.principal.principal_id
            result.applied = {"invited": "added", "added_existing": "added", "roles_added": "roles added"}.get(
                change.outcome, "unchanged"
            )
        if request_id:
            for result in results:
                person = people.get(result.number)
                self.admin.store.record_event(
                    ROW_EVENT,
                    actor.principal_id,
                    org.org_id,
                    "principal" if person else "row",
                    person or str(result.number),
                    "deny" if result.applied == "not added" else "allow",
                    json.dumps(
                        {"row": result.number, "applied": result.applied, "roles": result.roles, "fault": result.fault}
                    ),
                    request_id,
                )
        summary = summarize(results)
        self.admin.store.record_event(
            "person.import",
            actor.principal_id,
            org.org_id,
            "file",
            None,
            "allow",
            f"rows={summary.rows} added={sum(r.applied == 'added' for r in results)} "
            f"updated={sum(r.applied == 'roles added' for r in results)} "
            f"unchanged={sum(r.applied == 'unchanged' for r in results)} faults={summary.faults}",
            request_id,
        )
        LOG.info(
            "people_imported",
            extra={
                "org_id": org.org_id,
                "principal_id": actor.principal_id,
                "rows": summary.rows,
                "faults": summary.faults,
            },
        )
        return results


@dataclass
class UploadLimiter:
    """At most ``limit`` uploads per administrator per hour and kind (preview or apply), counted in this process."""

    limit: int = UPLOADS_PER_HOUR
    window: float = 3600.0
    clock: object = time.monotonic
    _seen: dict = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock)  # uploads run in worker threads (X-86)

    def hit(self, principal_id: str, kind: str) -> None:
        with self._lock:
            now = self.clock()
            queue = self._seen.setdefault((principal_id, kind), deque())
            while queue and now - queue[0] > self.window:
                queue.popleft()
            if len(queue) >= self.limit:
                raise ImportRateLimited("too many uploads in the last hour")
            queue.append(now)
