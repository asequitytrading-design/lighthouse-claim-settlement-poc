"""X-96: vendor differences live in ``platform/dialect.py``: other code asks the dialect what it can do, never its name."""

from __future__ import annotations

import ast
from pathlib import Path

from lighthouse_poc.platform.dialect import DatabricksDialect, PostgresDialect, SnowflakeDialect

SOURCE = Path(__file__).parents[1] / "src" / "lighthouse_poc"
# the factory that picks the engine adapter from the profile's setting, and the revisions (never edited once applied)
ALLOWED = {"platform/dialect.py", "platform/runtime.py"}


def _is_dialect_name(node: ast.AST) -> bool:
    """``<...dialect>.name`` or ``<...>.dialect``."""
    if not isinstance(node, ast.Attribute):
        return False
    if node.attr == "dialect":
        return True
    owner = node.value
    return node.attr == "name" and getattr(owner, "attr", getattr(owner, "id", "")).endswith("dialect")


def test_no_code_outside_the_dialect_compares_its_name():
    found = []
    for path in SOURCE.rglob("*.py"):
        where = path.relative_to(SOURCE).as_posix()
        if where in ALLOWED or "alembic/versions" in where:
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Compare) and any(map(_is_dialect_name, [node.left, *node.comparators])):
                found.append(f"{where}:{node.lineno}")
    assert not found, f"ask the dialect for a capability instead: {sorted(found)}"


def test_what_each_vendor_can_do():
    flags = (
        "supports_time_travel",
        "supports_vector_search",
        "supports_catalogs",
        "supports_delta_merge",
        "binds_views",
        "quick_reads",
    )

    def can(dialect):
        return {flag for flag in flags if getattr(dialect, flag)}

    assert can(DatabricksDialect()) == {
        "supports_time_travel",
        "supports_vector_search",
        "supports_catalogs",
        "supports_delta_merge",
    }
    assert can(PostgresDialect()) == {"binds_views", "quick_reads"}
    assert can(SnowflakeDialect()) == set()
    assert (DatabricksDialect().double_type, PostgresDialect().double_type) == ("DOUBLE", "DOUBLE PRECISION")
