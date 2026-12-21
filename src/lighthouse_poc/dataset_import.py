"""From an uploaded sample to records a person can review and pick (US6, ADR-030).

A sample is JSON Lines or a JSON array (records with ``inputs``, or flat objects), or CSV with a header
row. A table needs a role per column:

    input:<variable>   expected:<output field>   guidelines   expected_facts   case_id   ignore

``suggest_roles`` proposes them from the names, the person corrects them. ``review`` then says for every
record what stops it from being saved (errors) and what to look at (warnings). Nothing here stores or logs
content. Possible personal identifiers are named by kind only, and such records are not picked by default.
"""

from __future__ import annotations

import csv
import io
import json
import re
from dataclasses import dataclass
from typing import Any, Iterable

from .dataset_template import holds_template_text
from .exceptions import ConfigurationError
from .platform.dataset_versions import record_key

MAX_RECORDS = 500  # per upload
MAX_COLUMNS = 60
MAX_RECORD_CHARS = 30_000
IGNORE, CASE_ID, GUIDELINES, FACTS = "ignore", "case_id", "guidelines", "expected_facts"
_LISTS = (GUIDELINES, FACTS)
_JSON_NUMBER = re.compile(r"-?(0|[1-9]\d*)(\.\d+)?")


@dataclass(frozen=True)
class Sample:
    """``records`` when the file already has inputs per record, else a table: ``columns`` and ``rows``."""

    records: list[dict] | None = None
    columns: tuple[str, ...] = ()
    rows: tuple[dict[str, Any], ...] = ()


# ---------------------------------------------------------------------- read
def parse_records(text: str) -> list[dict]:
    """JSONL (one record per line) or a JSON array -> records; clear errors with line numbers."""
    records = []
    for number, item in _json_items(text):
        if not isinstance(item, dict) or not isinstance(item.get("inputs"), dict):
            raise ConfigurationError(f'Record {number}: needs an "inputs" object')
        if "expectations" in item and not isinstance(item["expectations"], dict):
            raise ConfigurationError(f'Record {number}: "expectations" must be an object')
        if not isinstance(item.get("tags") or {}, dict):
            raise ConfigurationError(f'Record {number}: "tags" must be an object')
        records.append(
            {
                "inputs": item["inputs"],
                "expectations": item.get("expectations") or {},
                "tags": {str(k): str(v) for k, v in (item.get("tags") or {}).items()},
            }
        )
    return records


def _json_items(text: str) -> list[tuple[int, Any]]:
    text = (text or "").lstrip("﻿").strip()
    if not text:
        raise ConfigurationError("No records: paste JSONL (one JSON object per line) or a JSON array")
    if text.startswith("["):
        try:
            items = list(enumerate(json.loads(text), start=1))
        except ValueError as exc:
            raise ConfigurationError(f"Not valid JSON: {exc}") from exc
    else:
        items = []
        for number, line in enumerate(text.splitlines(), start=1):
            if not line.strip():
                continue
            try:
                items.append((number, json.loads(line)))
            except ValueError as exc:
                raise ConfigurationError(f"Line {number} is not valid JSON: {exc.msg}") from exc
    _limit(len(items))
    return items


def _limit(count: int) -> None:
    if count > MAX_RECORDS:
        raise ConfigurationError(f"At most {MAX_RECORDS} records per upload")


def read_sample(text: str) -> Sample:
    text = (text or "").lstrip("﻿").strip()
    if not text:
        raise ConfigurationError("The sample is empty")
    if text[0] not in "[{":
        return _read_csv(text)
    items = _json_items(text)
    if not items:
        raise ConfigurationError("The sample has no records")
    if any(isinstance(item, dict) and "inputs" in item for _, item in items):
        return Sample(records=parse_records(text))
    for number, item in items:
        if not isinstance(item, dict) or not item:
            raise ConfigurationError(f"Record {number} is not a JSON object with fields")
    columns = tuple(dict.fromkeys(str(k) for _, item in items for k in item))
    _check_columns(columns)
    return Sample(columns=columns, rows=tuple(item for _, item in items))


def _read_csv(text: str) -> Sample:
    header = text.splitlines()[0]
    delimiter = max(",;\t", key=header.count)
    try:
        lines = [
            r
            for r in csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True)
            if any(c.strip() for c in r)
        ]
    except csv.Error as exc:
        raise ConfigurationError(f"Not a readable CSV file: {exc}") from exc
    columns = tuple(c.strip() for c in lines[0])
    _check_columns(columns)
    if len(lines) < 2:
        raise ConfigurationError("The CSV file needs a header row and at least one record below it")
    _limit(len(lines) - 1)
    for number, cells in enumerate(lines[1:], start=1):
        if len(cells) > len(columns):
            raise ConfigurationError(
                f"Record {number} has {len(cells)} cells but the header has {len(columns)}; "
                "put text that contains the separator in quotes"
            )
    return Sample(columns=columns, rows=tuple(dict(zip(columns, cells)) for cells in lines[1:]))


def _check_columns(columns: tuple[str, ...]) -> None:
    if not all(columns):
        raise ConfigurationError("Every column needs a name in the header row")
    if len(set(columns)) != len(columns):
        raise ConfigurationError("Two columns have the same name; rename one of them")
    if len(columns) > MAX_COLUMNS:
        raise ConfigurationError(f"At most {MAX_COLUMNS} columns")


# --------------------------------------------------------------------- roles
def _plain(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")


def suggest_roles(columns: Iterable[str], variables: list[str], output_fields: list[str]) -> dict[str, str]:
    """A role per column by its name. Where one variable and one column are left over, they are paired."""
    inputs, outputs = {_plain(v): v for v in variables}, {_plain(f): f for f in output_fields}
    roles: dict[str, str] = {}
    for column in columns:
        name = _plain(column)
        as_input = inputs.get(name) or inputs.get(re.sub(r"^inputs?_", "", name))
        as_output = outputs.get(re.sub(r"^(expected|expectations)_", "", name))
        if as_input:
            role = f"input:{as_input}"
        elif name in (CASE_ID, "id"):
            role = CASE_ID
        elif name in _LISTS:
            role = name
        elif as_output:
            role = f"expected:{as_output}"
        else:
            role = IGNORE if variables or not name else f"input:{name}"
        roles[column] = role if role not in roles.values() else IGNORE
    left = [v for v in variables if f"input:{v}" not in roles.values()]
    unused = [c for c, role in roles.items() if role == IGNORE]
    if len(left) == 1 and len(unused) == 1:
        roles[unused[0]] = f"input:{left[0]}"
    return roles


def build_records(sample: Sample, roles: dict[str, str]) -> list[dict]:
    """The table's rows as records, by the role of each column."""
    used = [r for c, r in roles.items() if c in sample.columns and r != IGNORE]
    for role in used:
        kind, _, target = role.partition(":")
        if role not in (CASE_ID, *_LISTS) and not (kind in ("input", "expected") and target):
            raise ConfigurationError(f"Unknown use of a column: {role[:60]}")
        if used.count(role) > 1:
            raise ConfigurationError(f"Two columns are used as {target or role}; choose one of them")
    records = []
    for row in sample.rows:
        record: dict[str, dict] = {"inputs": {}, "expectations": {}, "tags": {}}
        for column in (c for c in sample.columns if c in row):
            value, (kind, _, target) = row[column], roles.get(column, IGNORE).partition(":")
            if kind == "input":
                record["inputs"][target] = value
            elif value is None or (isinstance(value, str) and not value.strip()):
                continue  # an empty cell expects nothing
            elif kind == "expected":
                record["expectations"].setdefault("expected_fields", {})[target] = _typed(value)
            elif kind in _LISTS:
                record["expectations"][kind] = _as_list(value)
            elif kind == CASE_ID:
                record["tags"][CASE_ID] = str(value).strip()
        records.append(record)
    return records


def _typed(value: Any) -> Any:
    """A cell of an expected field is compared with JSON output: true, 12 and [..] become what they mean."""
    if not isinstance(value, str):
        return value
    text = value.strip()
    if text.lower() in ("true", "false"):
        return text.lower() == "true"
    if text[:1] in "[{" or _JSON_NUMBER.fullmatch(text):
        try:
            return json.loads(text)
        except ValueError:
            return text
    return text


def _as_list(value: Any) -> list:
    parsed = _typed(value)
    if isinstance(parsed, list):
        return parsed
    return [part.strip() for part in re.split(r"[\n|]", str(value)) if part.strip()]


# -------------------------------------------------------------------- review
_DIGITS = re.compile(r"(?<!\d)\d(?:[ -]?\d){12,15}(?!\d)")
_KINDS = (  # numbers that start with 000 are never issued: they are invented
    (
        "an e-mail address",
        re.compile(
            r"[\w.+-]+@(?!(?:[\w-]+\.)*(?:example\.(?:com|org|net)|example|test|invalid)\b)[\w-]+(?:\.[\w-]+)+", re.I
        ),
    ),
    ("a social security number", re.compile(r"(?<![\d-])(?!000)\d{3}-\d{2}-\d{4}(?![\d-])")),
    (
        "a government ID number",
        re.compile(r"(?<![\d-])(?!000)\d{3}([- ])\d{3}\1\d{3}(?![\d-])"),
    ),  # as in no_input_identifier_echo
    (
        "a phone number",
        re.compile(r"(?<![\d-])(?:\+?\d{1,2}[ .-]?)?(?:\(\d{3}\) ?|\d{3}[ .-])(?!555)\d{3}[ .-]\d{4}(?![\d-])"),
    ),
)


def personal_identifiers(record: dict) -> list[str]:
    """Kinds of personal identifiers the record may hold; never the values."""
    text = "\n".join(_strings([record.get("inputs"), record.get("expectations"), record.get("tags")]))
    found = [kind for kind, pattern in _KINDS if pattern.search(text)]
    if any(_luhn(re.sub(r"\D", "", m)) for m in _DIGITS.findall(text)):
        found.append("a payment card number")
    return found


def _strings(value: Any) -> Iterable[str]:
    if isinstance(value, dict):
        value = list(value.values())
    if isinstance(value, (list, tuple)):
        for item in value:
            yield from _strings(item)
    elif value is not None:
        yield str(value)


def _luhn(digits: str) -> bool:
    total = sum(int(d) if i % 2 == 0 else sum(divmod(2 * int(d), 10)) for i, d in enumerate(reversed(digits)))
    return total % 10 == 0


def with_case_ids(records: list[dict], taken: Iterable[str] = ()) -> list[dict]:
    """Every record gets a case_id: its own, the one among its inputs, or the next free SAMPLE-<n>."""
    used = {str(t) for t in taken} | {str(r["tags"][CASE_ID]) for r in records if r["tags"].get(CASE_ID)}
    out, number = [], 0
    for record in records:
        case = record["tags"].get(CASE_ID) or str(record["inputs"].get(CASE_ID) or "").strip()
        while not case:
            number += 1
            case = f"SAMPLE-{number:03d}" if f"SAMPLE-{number:03d}" not in used else ""
        used.add(case)
        out.append({**record, "tags": {**record["tags"], CASE_ID: case}})
    return out


def review(
    records: list[dict],
    variables: list[str],
    output_fields: list[str],
    existing: Iterable[dict] = (),
    decision_field: str | None = None,
) -> list[dict]:
    """[{record, errors, warnings, picked}]. ``existing``: records already in the dataset they go into."""
    from .guidance import decision_conflict

    existing = list(existing)
    ids = {record_key(r): "a record already in this dataset" for r in existing}
    same = {_inputs(r): "a record already in this dataset" for r in existing}
    out = []
    for record in with_case_ids(records, ids):
        errors, warnings = [], []
        inputs, expectations, case = record["inputs"], record["expectations"], record["tags"][CASE_ID]
        missing = [v for v in variables if inputs.get(v) is None]
        if missing or not inputs:
            errors.append(f"no value for {', '.join(missing)}" if missing else "no inputs")
        empty = [k for k, v in inputs.items() if isinstance(v, str) and not v.strip()]
        if empty and len(empty) == len(inputs):
            errors.append("every input is empty")
        elif empty:
            warnings.append(f"empty: {', '.join(empty)}")
        if len(json.dumps(record, default=str)) > MAX_RECORD_CHARS:
            errors.append(f"longer than {MAX_RECORD_CHARS:,} characters")
        if case in ids:
            errors.append(f"case_id {case} is also used by {ids[case]}")
        elif _inputs(record) in same:
            errors.append(f"same inputs as {same[_inputs(record)]}")
        ids.setdefault(case, "another record of this sample")
        same.setdefault(_inputs(record), case)
        identifiers = personal_identifiers(record)
        if identifiers:
            warnings.append(f"may hold {' and '.join(identifiers)}; replace it with an invented one")
        example = holds_template_text(_strings([inputs, expectations]))
        if example:
            warnings.append("still holds example text from the template; replace it with your own")
        expected = expectations.get("expected_fields")
        if expected is not None and not isinstance(expected, dict):
            errors.append("expected_fields must be an object")
        elif output_fields and set(expected or {}) - set(output_fields):
            warnings.append(
                f"expects fields the output does not have: {', '.join(sorted(set(expected) - set(output_fields)))}"
            )
        conflict = decision_conflict(record, decision_field) if isinstance(expected, dict) else None
        if conflict:
            warnings.append(conflict)
        if not any(expectations.values()):
            warnings.append("no expected answer: scorers that compare with one do not count for it")
        extra = [k for k in inputs if variables and k not in variables]
        if extra:
            warnings.append(f"inputs the use case does not define: {', '.join(extra)}")
        if "�" in json.dumps(record, ensure_ascii=False, default=str):
            warnings.append("some characters could not be read; save the file as UTF-8")
        out.append(
            {
                "record": record,
                "errors": errors,
                "warnings": warnings,
                "picked": not errors and not identifiers and not example,
            }
        )
    return out


def _inputs(record: dict) -> str:
    return json.dumps(record.get("inputs") or {}, sort_keys=True, default=str)


# ---------------------------------------------------------------------- save
def check_inputs(records: list[dict], variables: list[str]) -> None:
    """Every record must provide the variables the use case's prompts use."""
    for number, record in enumerate(records, start=1):
        missing = [v for v in variables if v not in record["inputs"]]
        if missing:
            raise ConfigurationError(
                f"Record {number} ({record['tags'].get('case_id', 'no case_id')}): "
                f"missing inputs {missing}; the use case's prompts need {variables}"
            )


def check_unique(records: list[dict]) -> None:
    """Two records with one case_id or the same inputs would be counted as one."""
    keys, inputs = set(), {}
    for record in records:
        key = record_key(record)
        if key in keys:
            raise ConfigurationError(
                f"Two records have the case_id {key}; each needs its own"
                if not key.startswith("h:")
                else "Two records have the same inputs; keep one of them"
            )
        if _inputs(record) in inputs:
            raise ConfigurationError(f"{inputs[_inputs(record)]} and {key} have the same inputs; keep one of them")
        keys.add(key)
        inputs[_inputs(record)] = key
