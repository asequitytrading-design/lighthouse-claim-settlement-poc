"""What a model is measured against (MM10, MG-D7): parameters with a limit, versioned.

A parameter is a *measure* (computed from the screening and the golden sets) or a *fact* (entered by a person with its
source). A change of the limit or of the requirement is a new version of the parameter; an assessment keeps the version
and the limit it used (``model_assessment_result``), so a changed limit never changes an old assessment.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable, Mapping

from ...exceptions import LighthouseError
from ..live import Live
from ..scd2 import Scd2Change, change_time

TABLE = "model_parameter"
DIRECTIONS = ("at_least", "at_most")
REQUIREMENTS = ("required", "information")
KINDS = ("measure", "fact")
COLUMNS = (
    "parameter_key",
    "version",
    "name",
    "param_group",
    "unit",
    "kind",
    "measure",
    "direction",
    "limit_value",
    "requirement",
    "choices",
    "description",
    "changed_by",
    "valid_from",
    "valid_to",
    "is_current",
)


class ParameterInvalid(LighthouseError):
    def __init__(self, fields: dict[str, str]):
        super().__init__("; ".join(f"{k}: {v}" for k, v in fields.items()))
        self.fields = fields


@dataclass(frozen=True)
class Parameter:
    key: str
    version: int
    name: str
    group: str
    unit: str
    kind: str
    measure: str | None
    direction: str
    limit: float | None
    requirement: str
    choices: tuple[str, ...]
    description: str

    @property
    def is_fact(self) -> bool:
        return self.kind == "fact"

    def as_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "version": self.version,
            "name": self.name,
            "group": self.group,
            "unit": self.unit,
            "kind": self.kind,
            "measure": self.measure,
            "direction": self.direction,
            "limit": self.limit,
            "requirement": self.requirement,
            "choices": list(self.choices),
            "description": self.description,
        }


def _number(value: Any) -> float | None:
    try:
        return None if value in (None, "") else float(value)
    except (TypeError, ValueError):
        return None


def parameter_from_row(row: Mapping[str, Any]) -> Parameter:
    return Parameter(
        key=str(row["parameter_key"]),
        version=int(row["version"]),
        name=str(row["name"]),
        group=str(row["param_group"]),
        unit=str(row.get("unit") or ""),
        kind=str(row["kind"]),
        measure=row.get("measure") or None,
        direction=str(row["direction"]),
        limit=_number(row.get("limit_value")),
        requirement=str(row["requirement"]),
        choices=tuple(c for c in str(row.get("choices") or "").split("|") if c),
        description=str(row.get("description") or ""),
    )


class ModelParameters(Live):
    """The current parameters by key; ``get()`` is None until the table has been read once."""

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

    def _load(self) -> dict[str, Parameter]:
        rows = self._query(f"SELECT {', '.join(COLUMNS)} FROM {self._table(TABLE)} WHERE is_current = TRUE")
        return {p.key: p for p in map(parameter_from_row, rows)}

    def parameters(self) -> list[Parameter]:
        found = self.get() or {}
        order = {"quality": 0, "behaviour": 1, "reliability": 2, "safety": 3, "performance": 4, "fact": 5}
        return sorted(found.values(), key=lambda p: (order.get(p.group, 9), p.name))

    def versions_used(self, keys_and_versions: list[tuple[str, int]]) -> list[Parameter]:
        """The versions an assessment used (read now, also closed ones)."""
        q = self._dialect.literal
        wanted = " OR ".join(f"(parameter_key = {q(k)} AND version = {q(v)})" for k, v in keys_and_versions)
        if not wanted:
            return []
        rows = self._query(f"SELECT {', '.join(COLUMNS)} FROM {self._table(TABLE)} WHERE {wanted}")
        return [parameter_from_row(r) for r in rows]

    def statements(
        self, current: Parameter, form: Mapping[str, Any], actor: str, at: datetime | None = None
    ) -> list[str]:
        """The next version of ``current`` with the limit and the requirement of ``form``; nothing else changes."""
        at, q = at or change_time(), self._dialect.literal
        limit, requirement = checked(current, form)
        values = {
            "version": current.version + 1,
            "limit_value": "" if limit is None else _text(limit),
            "requirement": requirement,
            "changed_by": actor[:200],
        }
        change = Scd2Change(self._table(TABLE), {"parameter_key": current.key}, COLUMNS, q)
        return change.statements(values, at, only_if=f"version = {current.version}")

    def new_fact(self, form: Mapping[str, Any], actor: str, at: datetime | None = None) -> tuple[Parameter, list[str]]:
        """A new fact for people to enter (a measure needs code, so only facts are added here)."""
        at, q = at or change_time(), self._dialect.literal
        key, name = str(form.get("key") or "").strip(), " ".join(str(form.get("name") or "").split())
        choices = tuple(c.strip() for c in form.get("choices") or [] if str(c).strip())
        errors: dict[str, str] = {}
        if not re.match(r"^[a-z][a-z0-9_]{2,40}$", key):
            errors["key"] = "Use 3 to 41 lower-case letters, digits or underscores, starting with a letter."
        elif key in (self.get() or {}):
            errors["key"] = "A parameter with this key exists."
        if not name or len(name) > 100:
            errors["name"] = "Enter a name of at most 100 characters."
        if str(form.get("requirement", "information")) not in REQUIREMENTS:
            errors["requirement"] = "Choose required or information."
        if any("|" in c or len(c) > 60 for c in choices):
            errors["choices"] = "Each choice is at most 60 characters and has no bar."
        if errors:
            raise ParameterInvalid(errors)
        parameter = Parameter(
            key,
            1,
            name,
            "fact",
            "",
            "fact",
            None,
            "at_least",
            None,
            str(form.get("requirement", "information")),
            choices,
            "",
        )
        row = {
            "parameter_key": key,
            "version": 1,
            "name": name,
            "param_group": "fact",
            "unit": "",
            "kind": "fact",
            "measure": None,
            "direction": "at_least",
            "limit_value": "",
            "requirement": parameter.requirement,
            "choices": "|".join(choices) or None,
            "description": "Entered by a person with its source",
            "changed_by": actor[:200],
            "valid_from": at,
            "valid_to": None,
            "is_current": True,
        }
        cells = ", ".join("NULL" if row[c] is None else q(row[c]) for c in COLUMNS)
        table = self._table(TABLE)
        sql = (
            f"INSERT INTO {table} ({', '.join(COLUMNS)}) SELECT {cells} "
            f"WHERE NOT EXISTS (SELECT 1 FROM {table} WHERE parameter_key = {q(key)})"
        )
        return parameter, [sql]


def _text(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else str(value)


def checked(current: Parameter, form: Mapping[str, Any]) -> tuple[float | None, str]:
    """The limit and requirement of a change, or :class:`ParameterInvalid` with a message per field."""
    errors: dict[str, str] = {}
    requirement = str(form.get("requirement", current.requirement))
    if requirement not in REQUIREMENTS:
        errors["requirement"] = "Choose required or information."
    limit = current.limit
    if not current.is_fact and "limit" in form:
        limit = _number(form.get("limit"))
        if limit is None:
            errors["limit"] = "Enter a number."
        elif limit < 0:
            errors["limit"] = "Enter zero or more."
        elif current.unit == "%" and limit > 100:
            errors["limit"] = "A percentage is at most 100."
        elif current.unit.startswith("score") and limit > 1:
            errors["limit"] = "A score is between 0 and 1."
    if current.is_fact and "limit" in form and form.get("limit") not in (None, ""):
        errors["limit"] = "A fact has no limit."
    if errors:
        raise ParameterInvalid(errors)
    return limit, requirement
