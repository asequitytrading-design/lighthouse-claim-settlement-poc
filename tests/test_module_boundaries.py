"""Module boundaries (Q12, ADR-049, spec-async-jobs QD-10): core, API, worker and web stay separable.

- Import contracts (`lint-imports`, configured in pyproject.toml): core never imports the API; once they exist, the
  worker never imports the API and API and worker meet only through the jobs contracts.
- The web talks to the API only over HTTP: the committed OpenAPI schema is current, every path the web calls exists in
  it, and nothing in the web reaches outside its folder.
"""

import json
import re
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "src" / "lighthouse_poc"
WEB = ROOT / "apps" / "lighthouse_demo" / "web"
CONFIG = tomllib.loads((ROOT / "pyproject.toml").read_text())["tool"]["importlinter"]
CONTRACTS = {c["id"]: c for c in CONFIG["contracts"]}
API_SIDE = {"api"}  # the API package; everything else in lighthouse_poc is core


def _lint_imports() -> str:
    exe = Path(sys.executable).with_name("lint-imports")
    if not exe.exists():
        pytest.fail("import-linter is missing: run python3 scripts/setup_local.py (extra dev)")
    return str(exe)


def _children(folder: Path) -> set[str]:
    return {
        p.stem
        for p in folder.iterdir()
        if (p.suffix == ".py" and p.stem != "__init__") or (p.is_dir() and (p / "__init__.py").exists())
    }


def test_the_contracts_hold():
    result = subprocess.run([_lint_imports()], cwd=ROOT, capture_output=True, text=True, timeout=300)
    assert result.returncode == 0, result.stdout[-3000:]
    assert "broken" in result.stdout and " 0 broken" in result.stdout


def test_every_package_is_either_core_or_api():
    core = {m.removeprefix("lighthouse_poc.") for m in CONTRACTS["core-never-imports-api"]["source_modules"]}
    present = _children(PACKAGE)
    assert present - core - API_SIDE == set(), "new package: add it to source_modules in pyproject.toml"
    assert core - present == set(), "a listed core package no longer exists: remove it from pyproject.toml"


def test_the_worker_and_jobs_contracts_come_with_their_packages():
    """Q2 adds lighthouse_poc.jobs and Q3 the worker: each brings its contract in the same pull request."""
    if (PACKAGE / "jobs").exists() or (ROOT / "src" / "lighthouse_worker").exists():
        assert "api-and-worker-only-through-jobs" in CONTRACTS
    if (ROOT / "src" / "lighthouse_worker").exists():
        assert "worker-never-imports-api" in CONTRACTS


def test_the_core_contract_breaks_on_a_forbidden_import(tmp_path):
    """Our own contract, applied to a copy-shaped package where one core module imports the API."""
    package = tmp_path / "lhfake"
    sources = [m.replace("lighthouse_poc", "lhfake") for m in CONTRACTS["core-never-imports-api"]["source_modules"]]
    package.mkdir()
    (package / "__init__.py").write_text("")
    (package / "api.py").write_text("ROUTES = []\n")
    for module in sources:
        (package / f"{module.split('.')[-1]}.py").write_text("")
    (package / "config.py").write_text("from lhfake.api import ROUTES  # the forbidden import\n")
    contract = {**CONTRACTS["core-never-imports-api"], "source_modules": sources, "forbidden_modules": ["lhfake.api"]}
    lines = [
        "[importlinter]",
        "root_packages =\n    lhfake",
        "include_external_packages = False",
        "",
        f"[importlinter:contract:{contract['id']}]",
        f"name = {contract['name']}",
        "type = forbidden",
        "source_modules =\n" + "\n".join(f"    {s}" for s in sources),
        "forbidden_modules =\n    lhfake.api",
    ]
    (tmp_path / ".importlinter").write_text("\n".join(lines) + "\n")
    result = subprocess.run(
        [_lint_imports(), "--config", ".importlinter"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=300,
        env={"PYTHONPATH": str(tmp_path), "PATH": "/usr/bin:/bin"},
    )
    assert result.returncode == 1 and "BROKEN" in result.stdout and "lhfake.config" in result.stdout


# ------------------------------------------------------------------------------------------- web <-> API over HTTP
def test_the_committed_openapi_schema_is_current():
    sys.path.insert(0, str(ROOT / "scripts"))
    try:
        import export_openapi
    finally:
        sys.path.pop(0)
    committed = (WEB / "openapi.json").read_text(encoding="utf-8")
    assert export_openapi.is_current(committed), (
        "the API changed: run python3 scripts/export_openapi.py and npm run api:types in apps/lighthouse_demo/web"
    )


def _web_sources():
    return [p for p in (WEB / "src").rglob("*") if p.suffix in (".ts", ".tsx") and "generated" not in p.parts]


def _schema_patterns() -> list[re.Pattern]:
    paths = json.loads((WEB / "openapi.json").read_text())["paths"]
    return [re.compile("^" + re.sub(r"\\\{[^}]+\\\}", r"[^/]+", re.escape(p)) + "$") for p in paths]


def test_every_path_the_web_calls_is_in_the_schema():
    called = set()
    for source in _web_sources():
        text = source.read_text(encoding="utf-8")
        for literal in re.findall(r'["`](/(?:api|auth)/[^"`]*)["`]', text):
            path = re.sub(r"/\$\{[\w.()]+\}", "/x", literal)  # a path segment from a variable
            path = path.split("${")[0].split("?")[0].rstrip("/")  # a conditional query string
            called.add(path)
    patterns = _schema_patterns()
    prefixes = {p.pattern for p in patterns}
    unknown = sorted(
        p for p in called if not any(rx.match(p) for rx in patterns) and not any(rx.match(p + "/x") for rx in patterns)
    )  # a prefix the client completes
    assert prefixes and called
    assert unknown == [], f"the web calls paths the API does not define: {unknown}"


def test_the_web_never_reaches_outside_its_folder():
    offenders = []
    for source in _web_sources():
        for target in re.findall(r'from\s+["\'](\.[^"\']+)["\']', source.read_text(encoding="utf-8")):
            resolved = (source.parent / target).resolve()
            if WEB not in resolved.parents:
                offenders.append(f"{source.relative_to(ROOT)} -> {target}")
    assert offenders == []


def test_the_web_build_regenerates_the_types():
    scripts = json.loads((WEB / "package.json").read_text())["scripts"]
    assert scripts["api:types"].startswith("openapi-typescript openapi.json -o src/generated/openapi.ts")
    assert scripts["build"].startswith("npm run -s api:types && ")
    assert (WEB / "src" / "generated" / "openapi.ts").exists()
    assert 'from "./generated/openapi"' in (WEB / "src" / "api.ts").read_text()


def test_the_generated_types_carry_the_generator_header():
    text = (WEB / "src" / "generated" / "openapi.ts").read_text()
    assert "This file was auto-generated by openapi-typescript" in text


def test_the_schema_ignores_how_a_fastapi_version_describes_uploads():
    sys.path.insert(0, str(ROOT / "scripts"))
    try:
        import export_openapi
    finally:
        sys.path.pop(0)
    older = {"file": {"type": "string", "contentMediaType": "application/octet-stream", "title": "File"}}
    newer = {
        "file": {"type": "string", "format": "binary", "contentMediaType": "application/octet-stream", "title": "File"}
    }
    assert (
        export_openapi._stable(older) == export_openapi._stable(newer) == {"file": {"type": "string", "title": "File"}}
    )
    assert export_openapi._stable({"format": "date-time"}) == {"format": "date-time"}  # other formats stay


def test_the_contract_ignores_wording_and_fastapi_own_parts_but_not_shapes():
    sys.path.insert(0, str(ROOT / "scripts"))
    try:
        import export_openapi
    finally:
        sys.path.pop(0)
    base = {
        "paths": {
            "/api/x": {
                "post": {
                    "summary": "Do x",
                    "responses": {"200": {"description": "OK"}, "422": {"description": "Validation Error"}},
                }
            }
        },
        "components": {
            "schemas": {
                "Req": {"title": "Req", "properties": {"a": {"type": "string", "title": "A"}}},
                "ValidationError": {"title": "ValidationError"},
            }
        },
    }
    reworded = {
        "paths": {"/api/x": {"post": {"summary": "Does x", "responses": {"200": {"description": "Fine"}}}}},
        "components": {
            "schemas": {
                "Req": {"title": "Request", "properties": {"a": {"type": "string"}}},
                "ValidationError": {"title": "ValidationError", "properties": {}},
            }
        },
    }
    assert export_openapi.contract(base) == export_openapi.contract(reworded)
    reshaped = {**base, "components": {"schemas": {"Req": {"properties": {"b": {"type": "string"}}}}}}
    assert export_openapi.contract(base) != export_openapi.contract(reshaped)
    property_named_title = {"properties": {"title": {"type": "string"}}}  # a field called "title" stays
    assert export_openapi.contract(property_named_title) == property_named_title
