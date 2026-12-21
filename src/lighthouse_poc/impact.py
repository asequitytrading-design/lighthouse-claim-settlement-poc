"""What retiring, archiving or revoking something would do, asked before it is done (ADR-037, X-46).

A ``GET .../impact`` route answers with this for the confirmation dialog. It uses the checks of the action
itself, so a dialog that shows no blocker and the action that follows agree. It never changes anything.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Iterable

SHOWN = 5


@dataclass
class Impact:
    """``blockers``: why it cannot be done yet; ``next``: what to do first; ``effects``: what else it changes."""

    blockers: list[str] = field(default_factory=list)
    next: list[str] = field(default_factory=list)
    effects: list[str] = field(default_factory=list)

    def block(self, reason: str, step: str) -> None:
        self.blockers.append(reason)
        self.next.append(step)

    def as_dict(self) -> dict[str, list[str]]:
        return asdict(self)


def named(names: Iterable[str]) -> str:
    """The first names, and how many more there are."""
    listed = list(names)
    more = len(listed) - SHOWN
    return ", ".join(listed[:SHOWN]) + (f" and {more} more" if more > 0 else "")


def count(number: int, one: str, many: str | None = None) -> str:
    return f"{number} {one if number == 1 else many or one + 's'}"
