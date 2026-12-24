#!/usr/bin/env python3
"""Export the API's OpenAPI schema for the web client (Q12, ADR-049, spec-async-jobs QD-10).

The web talks to the API only over HTTP; this schema is the contract between them. It is committed at
apps/lighthouse_demo/web/openapi.json; `npm run build` turns it into TypeScript types (src/generated/openapi.ts,
`npm run api:types`). A route or request model that changes without a new export fails
tests/test_module_boundaries.py, and a client that no longer matches the types fails the web build.

    python3 scripts/export_openapi.py            write the schema
    python3 scripts/export_openapi.py --check    exit 1 when the committed schema is out of date

The check compares the *contract* (`contract()`): paths, methods, parameters, request and response shapes. Titles,
descriptions, FastAPI's own validation-error parts and the way a version describes uploads are left out, so a FastAPI
or pydantic release that only renders them differently does not fail every pull request. After upgrading either one,
re-export anyway so the committed file matches what this machine generates.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / "apps" / "lighthouse_demo" / "web" / "openapi.json"


def _stable(node):
    """FastAPI versions describe an uploaded file differently (``format: binary`` and/or ``contentMediaType``); the
    contract is the same, so neither goes into the committed schema."""
    if isinstance(node, dict):
        return {
            k: _stable(v)
            for k, v in node.items()
            if not (k == "format" and v == "binary")
            and not (k == "contentMediaType" and v == "application/octet-stream")
        }
    if isinstance(node, list):
        return [_stable(v) for v in node]
    return node


FASTAPI_OWN = ("HTTPValidationError", "ValidationError")  # FastAPI's 422 body: its shape changes by version
WORDING = ("title", "description", "summary")


def contract(node, key: str | None = None):
    """The part of a schema the web relies on: no wording, no FastAPI-owned validation errors, keys sorted."""
    if isinstance(node, dict):
        out = {}
        for k, v in node.items():
            if k in WORDING and not isinstance(v, dict):
                continue
            if key == "schemas" and k in FASTAPI_OWN or key == "responses" and k == "422":
                continue
            out[k] = contract(v, k)
        return out
    if isinstance(node, list):
        return [contract(v) for v in node]
    return node


def no_workspace() -> None:
    """Building the app starts background reads of the platform store. Run by hand, they must not sign in to a
    Databricks workspace with the developer's own configuration: a schema export needs no workspace."""
    for name in [n for n in os.environ if n.startswith("DATABRICKS_")]:
        del os.environ[name]
    os.environ["DATABRICKS_CONFIG_FILE"] = os.devnull


def live_schema() -> dict:
    os.environ.setdefault("MLFLOW_DISABLE_AGENT_HINT", "1")
    src = str(ROOT / "src")
    added = src not in sys.path
    if added:
        sys.path.insert(0, src)
    try:
        from lighthouse_poc.api.app import create_app

        return _stable(create_app().openapi())
    finally:
        if added:
            sys.path.remove(src)


def schema_text() -> str:
    return json.dumps(live_schema(), indent=1, sort_keys=True, ensure_ascii=False) + "\n"


def is_current(committed_text: str) -> bool:
    return contract(json.loads(committed_text)) == contract(live_schema())


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--check", action="store_true", help="Compare with the committed schema; write nothing")
    args = parser.parse_args()
    no_workspace()
    if args.check:
        if not TARGET.exists() or not is_current(TARGET.read_text(encoding="utf-8")):
            print(
                f"{TARGET.relative_to(ROOT)} is out of date: run python3 scripts/export_openapi.py, then "
                "npm run api:types in apps/lighthouse_demo/web, and commit both",
                file=sys.stderr,
            )
            return 1
        print("OpenAPI schema is current")
        return 0
    text = schema_text()
    TARGET.write_text(text, encoding="utf-8")
    print(f"wrote {TARGET.relative_to(ROOT)} ({len(json.loads(text)['paths'])} paths)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
