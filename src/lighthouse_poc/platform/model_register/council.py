"""The model council's decisions (MM11, MG-D6, MG-D7, MG-D12, MG-D13).

A council member decides on a register entry: **allow** it (with or without conditions), **reject** it or **withdraw** it.
A decision writes the entry's next version with its new status, uses, conditions and review date, and one record in
``model_decision`` that is never changed. Nobody decides on their own proposal: anyone who saved the entry since the
council last decided on it (``savers_since_decision``, as the register's file import does, MM9) is refused, unless they
hold the superadmin's override (ADR-045), which the caller audits. The approvals imported by someone who is not on the
council (``to_confirm``) are confirmed one by one or many at a time.

Rules only: reading and writing go through :class:`~lighthouse_poc.platform.model_register.register.ModelRegister`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable, Iterable, Mapping, Sequence

from ...csv_file import write_csv
from ...exceptions import LighthouseError
from .register import USES, USES_OF_TYPE, RegisterEntry, _control, _norm

ALLOW, REJECT, WITHDRAW = "allow", "reject", "withdraw"
DECISIONS = (ALLOW, REJECT, WITHDRAW)
STATUS_OF = {ALLOW: "allowed", REJECT: "rejected", WITHDRAW: "withdrawn"}  # model_decision.decision is the status
# what each decision may follow: allowing an allowed entry renews it at its review (MG-D12)
FROM = {
    ALLOW: ("proposed", "to_confirm", "allowed"),
    REJECT: ("proposed", "to_confirm"),
    WITHDRAW: ("allowed",),
}
WAITING = ("proposed", "to_confirm")
ENDING_SOON_DAYS = 90  # an allowed model whose provider retires it within this many days is listed as ending soon
LIMITS = {"rationale": 1000, "conditions": 1000}
FIELDS = ("decision", "uses", "conditions", "rationale", "review_on", "version")

# outcomes of confirming many approvals at once
CONFIRMED, NOT_WAITING, OWN, NOT_FOUND, CHANGED = (
    "confirmed",
    "no_longer_waiting",
    "own_proposal",
    "not_found",
    "changed_meanwhile",
)
MAX_CONFIRM = 200


class DecisionInvalid(LighthouseError):
    """The dialog has errors; ``fields`` maps each field to what is wrong with it."""

    def __init__(self, fields: dict[str, str]):
        super().__init__("; ".join(f"{k}: {v}" for k, v in fields.items()))
        self.fields = fields


class DecisionRefused(LighthouseError):
    """The decision cannot be made as asked. ``reason`` is a short code for logs; the message says why and what next."""

    def __init__(self, message: str, reason: str):
        super().__init__(message)
        self.reason = reason


@dataclass(frozen=True)
class Decision:
    """A decision the council made: the entry as it becomes, and the reason recorded with it."""

    decision: str
    entry: RegisterEntry
    rationale: str
    overridden: bool = False  # the superadmin decided on their own proposal (ADR-045)

    @property
    def status(self) -> str:
        return STATUS_OF[self.decision]


def is_own(actor: str, savers: Iterable[str]) -> bool:
    return _norm(actor) in {_norm(s) for s in savers if s}


def _text(raw: Mapping[str, Any], name: str, errors: dict[str, str]) -> str:
    value = str(raw.get(name) or "").strip()
    if len(value) > LIMITS[name] or _control(value):
        errors[name] = f"can have at most {LIMITS[name]} characters, without control characters"
    return value


def decision_from_form(
    raw: Mapping[str, Any],
    current: RegisterEntry,
    actor: str,
    savers: Callable[[], Iterable[str]],
    override: bool = False,
    today: date | None = None,
) -> Decision:
    """The decision the dialog asks for on ``current``, or :class:`DecisionInvalid` (a field) or
    :class:`DecisionRefused` (the entry or the person). ``savers`` is asked only when everything else holds; ``override``:
    the person holds the superadmin's override, so their own proposal is decided and said so."""
    day = today or date.today()
    errors: dict[str, str] = {}
    unknown = sorted(set(raw) - set(FIELDS))
    errors.update({name: "is not part of a decision" for name in unknown})
    decision = str(raw.get("decision") or "")
    if decision not in DECISIONS:
        errors["decision"] = "must be one of " + ", ".join(DECISIONS)
    rationale = _text(raw, "rationale", errors)
    if not rationale and "rationale" not in errors:
        errors["rationale"] = "is required: the record says why"
    conditions = _text(raw, "conditions", errors) or None
    review_on: date | None = None
    given = str(raw.get("review_on") or "").strip()
    if given:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", given):
            errors["review_on"] = "must be a date, such as 2027-03-31"
        else:
            try:
                review_on = date.fromisoformat(given)
            except ValueError:
                errors["review_on"] = "must be a real date, such as 2027-03-31"
        if review_on is not None and review_on <= day:
            errors["review_on"] = "must be after today"
    uses = current.uses
    if decision == ALLOW:
        asked = raw.get("uses", list(current.uses))
        if not isinstance(asked, (list, tuple)) or not all(isinstance(u, str) for u in asked) or set(asked) - set(USES):
            errors["uses"] = "must be some of " + ", ".join(USES)
        else:
            uses = tuple(u for u in USES if u in asked)
            possible = USES_OF_TYPE.get(current.type, ())
            if set(uses) - set(possible):
                errors["uses"] = (
                    f"cannot include {', '.join(sorted(set(uses) - set(possible)))} for a {current.type} model"
                )
            elif possible and not uses:
                errors["uses"] = "needs at least one use: " + " or ".join(possible)
    if errors:
        raise DecisionInvalid(errors)
    if str(raw.get("version") or "") != str(current.valid_from or ""):
        raise DecisionRefused(
            "The register entry was changed while you were deciding, so nothing was decided. "
            "Please look at it again and decide on what it says now.",
            "changed",
        )
    if current.status not in FROM[decision]:
        word = {ALLOW: "allowed", REJECT: "rejected", WITHDRAW: "withdrawn"}[decision]
        raise DecisionRefused(
            f"A model that is {current.status.replace('_', ' ')} cannot be {word}, so nothing was decided.",
            "not_allowed_now",
        )
    overridden = False
    if is_own(actor, savers()):
        if not override:
            raise DecisionRefused(
                "You proposed or changed this entry since the council last decided on it, so another member of the "
                "council decides on it. Nothing was decided.",
                "own_proposal",
            )
        overridden = True
    if decision == ALLOW:
        entry = replace(current, status="allowed", uses=uses, conditions=conditions, review_on=review_on)
    else:  # what was allowed stays on record as it was; only the status moves
        entry = replace(current, status=STATUS_OF[decision])
    return Decision(decision, entry, rationale, overridden)


@dataclass
class Confirmation:
    """One approval of a list confirmed at once, or why not."""

    register_id: str
    outcome: str
    label: str = ""
    entry: RegisterEntry | None = None
    overridden: bool = False  # the superadmin confirmed their own proposal (ADR-045), audited as such

    def as_dict(self) -> dict[str, Any]:
        return {"register_id": self.register_id, "outcome": self.outcome, "label": self.label}


def confirmations(
    shown: Mapping[str, str],
    entries: Mapping[str, RegisterEntry],
    actor: str,
    savers: Callable[[RegisterEntry], Iterable[str]],
    override: bool = False,
) -> list[Confirmation]:
    """The approvals to confirm (MG-D7), each with its outcome: confirmed (allowed as it was imported), no longer waiting
    (someone decided meanwhile), changed meanwhile (a file imported again changed what the person saw: its uses or
    conditions), the person's own proposal, or not found. ``shown``: each register ID with the version (``valid_from``)
    the person saw, in the order given; a confirmation never covers content nobody saw (review of #279)."""
    found: list[Confirmation] = []
    for register_id, version in shown.items():
        entry = entries.get(register_id)
        if entry is None:
            found.append(Confirmation(register_id, NOT_FOUND))
        elif entry.status != "to_confirm":
            found.append(Confirmation(register_id, NOT_WAITING, entry.label()))
        elif str(version or "") != str(entry.valid_from or ""):
            found.append(Confirmation(register_id, CHANGED, entry.label()))
        else:
            own = is_own(actor, savers(entry))
            if own and not override:
                found.append(Confirmation(register_id, OWN, entry.label()))
            else:
                found.append(
                    Confirmation(
                        register_id, CONFIRMED, entry.label(), replace(entry, status="allowed"), overridden=own
                    )
                )
    return found


def queue_filter(entry: RegisterEntry, wanted: str, today: date | None = None) -> bool:
    """The council's views of the register: waiting (proposed and approvals to confirm), review overdue (MG-D12), and
    ending soon (allowed, and the provider retires it within ``ENDING_SOON_DAYS``)."""
    day = today or date.today()
    if wanted == "waiting":
        return entry.status in WAITING
    if wanted == "review_overdue":
        return bool(entry.status == "allowed" and entry.review_on and entry.review_on < day)
    if wanted == "ending_soon":
        return bool(
            entry.status == "allowed" and entry.retires_on and entry.retires_on <= day + timedelta(ENDING_SOON_DAYS)
        )
    return False


DECISION_COLUMNS = (
    "decided_at",
    "provider",
    "model",
    "versions",
    "decision",
    "uses",
    "conditions",
    "review_on",
    "rationale",
    "reference",
    "source",
    "decided_by",
    "register_id",
    "decision_id",
)


AS_DECIDED = ("provider", "model", "versions", "type", "platforms")


def _moment(value: Any) -> datetime | None:
    try:
        found = datetime.fromisoformat(str(value).replace("Z", "+00:00")) if value else None
    except ValueError:
        return None
    if found is not None and found.tzinfo is None:
        found = found.replace(tzinfo=timezone.utc)
    return found


def as_decided(decision: Mapping[str, Any], history: Sequence[Mapping[str, Any]]) -> dict[str, Any] | None:
    """The entry as the decision saw it: the version it wrote (the same time as ``decided_at``: the council and the file
    import write both with one time), else the version that was current then. Never today's entry: an edit after the
    decision changes the entry, not what was decided (review of #279). None when no such version is in the history."""
    when = _moment(decision.get("decided_at"))
    if when is None:
        return None
    before = [v for v in history if (_moment(v.get("valid_from")) or when) <= when]
    if not before:
        return None
    chosen = max(before, key=lambda v: _moment(v.get("valid_from")) or when)
    return {k: chosen.get(k) for k in AS_DECIDED}


def with_versions(
    decisions: Iterable[Mapping[str, Any]], histories: Mapping[str, Sequence[Mapping[str, Any]]]
) -> list[dict[str, Any]]:
    """Each decision with ``as_decided``: the entry's provider, model, versions, type and platforms when it was decided."""
    return [{**d, "as_decided": as_decided(d, histories.get(str(d.get("register_id")), []))} for d in decisions]


def decisions_csv(decisions: Iterable[Mapping[str, Any]]) -> str:
    """Every decision for the council's records, newest first, with the entry as it was decided (``with_versions``);
    cells that a spreadsheet would run are written safely (``csv_file.write_csv``)."""
    rows = []
    for d in decisions:
        seen = d.get("as_decided") or {}
        rows.append(
            [
                str(d.get("decided_at") or "")[:19],
                seen.get("provider") or "",
                seen.get("model") or "",
                seen.get("versions") or "",
                d.get("decision") or "",
                ";".join(d.get("uses") or ()),
                d.get("conditions") or "",
                d.get("review_on") or "",
                d.get("rationale") or "",
                d.get("reference") or "",
                d.get("source") or "",
                d.get("decided_by") or "",
                d.get("register_id") or "",
                d.get("decision_id") or "",
            ]
        )
    return write_csv(list(DECISION_COLUMNS), rows)
