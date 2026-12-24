"""The state of one parameter for one model (MM10): met, not met, missing or information.

Only a value that was measured and is on the right side of the limit is *met*. A value that could not be measured (a model
that failed, timed out or returned nothing, a judge of the same family, a fact nobody entered) is *missing*, and a required
parameter that is missing keeps the scorecard incomplete. Nothing here ever turns a failure into *met*.
"""

from __future__ import annotations

from dataclasses import dataclass

from .parameters import Parameter

MET, NOT_MET, MISSING, INFORMATION = "met", "not_met", "missing", "information"
STATES = (MET, NOT_MET, MISSING, INFORMATION)


@dataclass(frozen=True)
class Outcome:
    """What a measure found: a value (None when it could not be measured), the cases it rests on, and why not."""

    value: float | str | None = None
    cases: int | None = None
    reason: str = ""
    run_id: str | None = None


def state_of(parameter: Parameter, value: float | str | None) -> str:
    if value is None or value == "":
        return MISSING
    if parameter.requirement != "required":
        return INFORMATION
    if parameter.is_fact:
        return MET  # a required fact is met by being entered (and, when it has choices, one of them)
    try:
        number = float(value)
    except (TypeError, ValueError):
        return MISSING
    if parameter.limit is None:
        return MISSING
    ok = number >= parameter.limit if parameter.direction == "at_least" else number <= parameter.limit
    return MET if ok else NOT_MET


def complete(states: list[tuple[str, str]]) -> bool:
    """A scorecard is complete when no *required* parameter is missing: ``states`` is (requirement, state) per row."""
    return not any(requirement == "required" and state == MISSING for requirement, state in states)


def verdict(states: list[tuple[str, str]]) -> str:
    """meets (every required parameter met) | does_not_meet | incomplete. A fact for the council, not a decision."""
    if any(r == "required" and s == NOT_MET for r, s in states):
        return "does_not_meet"
    if not complete(states):
        return "incomplete"
    return "meets"
