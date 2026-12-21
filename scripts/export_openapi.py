#!/usr/bin/env python3
"""Export the API's OpenAPI schema for the web client (Q12, ADR-049, spec-async-jobs QD-10).

The web talks to the API only over HTTP; this schema is the contract between them. It is committed at
apps/lighthouse_demo/web/openapi.json; `npm run build` turns it into TypeScript types (src/generated/openapi.ts,
`npm run api:types`). A route or request model that changes without a new export fails
tests/test_module_boundaries.py, and a client that no longer matches the types fails the web build.

    python3 scripts/export_openapi.py            write the schema
    python3 scripts/export_openapi.py --check    exit 1 when the committed schema is out of date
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
        return {k: _stable(v) for k, v in node.items()
                if not (k == "format" and v == "binary") and not (k == "contentMediaType" and v == "application/octet-stream")}
    if isinstance(node, list):
        return [_stable(v) for v in node]
    return node


def schema_text() -> str:
    os.environ.setdefault("MLFLOW_DISABLE_AGENT_HINT", "1")
    sys.path.insert(0, str(ROOT / "src"))
    from lighthouse_poc.api.app import create_app
    schema = _stable(create_app().openapi())
    return json.dumps(schema, indent=1, sort_keys=True, ensure_ascii=False) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--check", action="store_true", help="Compare with the committed schema; write nothing")
    args = parser.parse_args()
    text = schema_text()
    if args.check:
        if not TARGET.exists() or TARGET.read_text(encoding="utf-8") != text:
            print(f"{TARGET.relative_to(ROOT)} is out of date: run python3 scripts/export_openapi.py, then "
                  "npm run api:types in apps/lighthouse_demo/web, and commit both", file=sys.stderr)
            return 1
        print("OpenAPI schema is current")
        return 0
    TARGET.write_text(text, encoding="utf-8")
    print(f"wrote {TARGET.relative_to(ROOT)} ({len(json.loads(text)['paths'])} paths)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
