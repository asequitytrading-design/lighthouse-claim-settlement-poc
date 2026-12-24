"""Which versions of a model a register entry covers (MM8).

A rule is written in one of four forms (docs/spec-model-management.md, *Data*):

    (empty)    the model has no version
    4.6        exactly this version
    4.5-4.8    from 4.5 up to and including 4.8
    6.x        every version that starts with 6 (``4.5.x``: every 4.5 version)

Versions are dotted whole numbers, compared number by number, so 4.10 comes after 4.9 and is not inside 4.5-4.8.
Trailing zeros do not count (4.6 equals 4.6.0). A range ends where its upper version ends: 4.8.1 is after 4.8.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

NONE, EXACT, RANGE, PREFIX = "none", "exact", "range", "prefix"
_VERSION = r"\d{1,6}(?:\.\d{1,6}){0,4}"
_EXACT = re.compile(rf"({_VERSION})")
_RANGE = re.compile(rf"({_VERSION})\s*-\s*({_VERSION})")
_PREFIX = re.compile(rf"({_VERSION})\.[xX]|(\d{{1,6}})\.[xX]")
_HIGH = 10**9  # above any version number: the end of "every version that starts with ..."

Version = tuple[int, ...]


class VersionRuleInvalid(ValueError):
    """The text is none of the four forms."""


def parse_version(text: str) -> Version:
    """``4.10`` -> (4, 10). Trailing zeros are dropped, so 4.6 and 4.6.0 are the same version."""
    text = (text or "").strip()
    if not _EXACT.fullmatch(text):
        raise VersionRuleInvalid(f"{text!r} is not a version (whole numbers with dots, such as 4.6)")
    numbers = [int(part) for part in text.split(".")]
    while numbers and numbers[-1] == 0:
        numbers.pop()
    return tuple(numbers)


@dataclass(frozen=True)
class VersionRule:
    kind: str
    low: Version = ()
    high: Version = ()
    text: str = ""

    @classmethod
    def parse(cls, raw: str | None) -> "VersionRule":
        text = " ".join(str(raw or "").split())
        if not text:
            return cls(NONE)
        if (m := _RANGE.fullmatch(text)) is not None:
            low, high = parse_version(m.group(1)), parse_version(m.group(2))
            if low > high:
                raise VersionRuleInvalid(f"{text!r}: the range starts after it ends")
            return cls(RANGE, low, high, f"{m.group(1)}-{m.group(2)}")
        if text.lower().endswith(".x") and _EXACT.fullmatch(text[:-2]):
            # the upper end keeps the prefix's own numbers, zeros included: 4.0.x ends at 4.0.<anything>, not at 4.<anything>
            own = tuple(int(part) for part in text[:-2].split("."))
            return cls(PREFIX, parse_version(text[:-2]), own + (_HIGH,), text[:-2] + ".x")
        if _EXACT.fullmatch(text):
            version = parse_version(text)
            return cls(EXACT, version, version, text)
        raise VersionRuleInvalid(f"{text!r} is not a version rule: use 4.6, 4.5-4.8, 6.x, or leave it empty")

    def matches(self, version: str | None) -> bool:
        """Whether a model's own version is covered. An empty rule covers a model with no version, and only that."""
        text = (version or "").strip()
        if self.kind == NONE:
            return not text
        if not text:
            return False
        try:
            found = parse_version(text)
        except VersionRuleInvalid:
            return False
        return self.low <= found <= self.high

    def overlaps(self, other: "VersionRule") -> bool:
        """Whether some version is covered by both rules (two entries of one model may not overlap)."""
        if self.kind == NONE or other.kind == NONE:
            return self.kind == other.kind
        return self.low <= other.high and other.low <= self.high

    def __str__(self) -> str:
        return self.text or "no version"
