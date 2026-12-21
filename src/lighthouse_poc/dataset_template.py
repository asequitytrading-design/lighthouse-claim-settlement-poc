"""A file to start a golden dataset from: two example records in the exact format the upload reads (X-45).

The columns come from the use case, the kind of each value (text, yes/no, number, list) from its known
records; their content is never used. ``holds_template_text`` finds examples nobody replaced, so that the
review does not pick them.
"""

from __future__ import annotations

import csv
import io
import json
import re
from typing import Any, Iterable

from .builtin_gates import DECISION_FIELD

FORMATS = ("csv", "json", "jsonl")
EXAMPLES = 2
_MARK = re.compile(r"^Example \d+: replace with ")


def holds_template_text(values: Iterable[str]) -> bool:
    return any(_MARK.match(v) for v in values)


def template_records(shape: dict, known: Iterable[dict] = ()) -> list[dict]:
    """Example records for a use case: every input, every output field, guidelines, facts and a case ID."""
    from .guidance import NOT_DETERMINED  # guidance reads dataset_import, which reads this module

    known = list(known)
    variables = list(shape.get("input_variables") or []) or ["question"]
    outputs = list(shape.get("output_fields") or [])
    decision = shape.get("decision_field") or DECISION_FIELD
    records = []
    for n in range(1, EXAMPLES + 1):
        case = f"EXAMPLE-{n:03d}"
        inputs = {v: case if v == "case_id" else _example(n, f"the {v}", _kind(known, v, "inputs")) for v in variables}
        expected = {
            f: NOT_DETERMINED
            if f == decision
            else _example(n, f"the correct {f}", _kind(known, f, "expectations", "expected_fields"))
            for f in outputs
        }
        records.append(
            {
                "inputs": inputs,
                "expectations": {
                    **({"expected_fields": expected} if expected else {}),
                    "guidelines": [_text(n, "a rule a good answer follows"), _text(n, "another rule, or remove it")],
                    "expected_facts": [_text(n, "a fact the answer must contain")],
                },
                "tags": {"case_id": case},
            }
        )
    return records


def template_file(shape: dict, kind: str, known: Iterable[dict] = ()) -> str:
    records = template_records(shape, known)
    if kind == "json":
        return json.dumps(records, indent=2, ensure_ascii=False) + "\n"
    if kind == "jsonl":
        return "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records)
    if kind != "csv":
        raise ValueError(f"unknown template format {kind}")
    out = io.StringIO(newline="")
    rows = [_row(r) for r in records]
    writer = csv.DictWriter(out, fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue()


def _row(record: dict) -> dict[str, str]:
    """``expected_`` keeps an output field apart from an input of the same name; lists are split at ``|``."""
    expectations = record["expectations"]
    row = {"case_id": record["tags"]["case_id"]}
    row |= {k: ", ".join(v) if isinstance(v, list) else _cell(v) for k, v in record["inputs"].items()}
    row |= {f"expected_{k}": _cell(v) for k, v in (expectations.get("expected_fields") or {}).items()}
    for name in ("guidelines", "expected_facts"):
        row.setdefault(name, " | ".join(expectations[name]))
    return row


def _cell(value: Any) -> str:
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def _text(n: int, what: str) -> str:
    return f"Example {n}: replace with {what}"


def _example(n: int, what: str, kind: type) -> Any:
    if kind is bool:
        return n % 2 == 1
    if kind in (int, float):
        return n
    if kind is list:
        return [_text(n, f"{what}, first item"), _text(n, f"{what}, second item")]
    return _text(n, what)


def _kind(known: list[dict], name: str, *path: str) -> type:
    for record in known:
        found: Any = record
        for key in path:
            found = found.get(key) if isinstance(found, dict) else None
        value = found.get(name) if isinstance(found, dict) else None
        if value is not None:
            return type(value)
    return str
