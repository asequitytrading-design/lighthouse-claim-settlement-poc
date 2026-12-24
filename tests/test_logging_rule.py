"""X-113 (ADR-057): one way to log. What the code logs is checked here, so a pull request cannot drop a field
silently or log something it must not. Ruff covers the rest (print, f-strings, direct loggers, OpenTelemetry)."""

from __future__ import annotations

import ast
import re
from pathlib import Path

from lighthouse_poc.logging_config import FIELDS

ROOT = Path(__file__).resolve().parents[1]
JOB_SCRIPTS = ("evaluate.py", "register_prompt.py", "load_eval_dataset.py")
CHECKED = [*(ROOT / "src").rglob("*.py"), *(p for name in JOB_SCRIPTS if (p := ROOT / "scripts" / name).exists())]
METHODS = {"debug", "info", "warning", "error", "exception", "critical"}
# Never a field: what people or models wrote, and anything that lets someone in.
FORBIDDEN = re.compile(
    r"(^|_)(e?mail|token|secret|password|prompt|response|answer|content|text|body|cookie|session|sql)($|_)"
)
ALLOWED = {"prompt_name", "prompt_version", "prompt_tokens", "completion_tokens", "sql_ms", "sql_statements"}


def _extra_keys(path: Path):
    """``(line, key)`` for every literal field name of a logging call, also through a dict variable."""
    tree = ast.parse(path.read_text())
    named: dict[str, list[ast.Dict]] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Dict):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    named.setdefault(target.id, []).append(node.value)

    def keys(value: ast.expr, seen: frozenset[str] = frozenset()):
        if isinstance(value, ast.Dict):
            for key, item in zip(value.keys, value.values, strict=True):
                if key is None:
                    yield from keys(item, seen)
                elif isinstance(key, ast.Constant):
                    yield key.lineno, key.value
        elif isinstance(value, ast.Name) and value.id not in seen:
            for found in named.get(value.id, []):
                yield from keys(found, seen | {value.id})
        elif isinstance(value, ast.BinOp):
            yield from keys(value.left, seen)
            yield from keys(value.right, seen)

    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in METHODS:
            for keyword in node.keywords:
                if keyword.arg == "extra":
                    yield from keys(keyword.value)


def test_every_logged_field_is_on_the_list():
    missing = sorted(
        f"{path.relative_to(ROOT)}:{line} {key}"
        for path in CHECKED
        for line, key in _extra_keys(path)
        if key not in FIELDS
    )
    assert not missing, "add the field to logging_config.FIELDS (or do not log it): " + "; ".join(missing)


def test_no_field_on_the_list_could_hold_text_or_a_key():
    assert sorted(name for name in FIELDS - ALLOWED if FORBIDDEN.search(name)) == []


def test_the_scan_sees_the_fields_it_is_meant_to_see():
    """A scan that silently found nothing would pass the test above."""
    found = {key for path in CHECKED for _, key in _extra_keys(path)}
    assert len(found) > 100 and {"reference", "job_id", "error_code", "latency_ms", "step"} <= found
