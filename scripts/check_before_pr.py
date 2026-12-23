#!/usr/bin/env python3
"""Run every check a pull request needs, locally, before it is opened for review.

    python3 scripts/check_before_pr.py            all checks on the current branch
    python3 scripts/check_before_pr.py --no-ui    skip the UI checks even when UI files changed
    python3 scripts/check_before_pr.py --no-postgres   no Postgres on this machine: skip the Postgres platform tests
                                                       here (marked ⏭️ in the summary); CI's `test` job runs them

What it runs (the same as CI's `test` job, so a pull request is green before anyone looks at it):

  1. Branch       not the base branch (the remote's default, e.g. `dev`) or `main`; merges cleanly with it
                  (a conflict, e.g. in the backlog file, fails)
  2. ruff         ruff check . and ruff format --check . (layout: run `ruff format .` and, in the web folder, `npm run format`)
  3. pytest       the whole suite, with the Postgres platform tests against the local demo-pg
                  (`LIGHTHOUSE_TEST_PG_URL`, default database `lighthouse` on 127.0.0.1:5434; each run uses its
                  own schema prefix and drops it). Any Postgres 16 will do, e.g.
                  docker run -d -p 5434:5432 -e POSTGRES_DB=lighthouse -e POSTGRES_USER=lighthouse \
                      -e POSTGRES_PASSWORD=lighthouse-local-only pgvector/pgvector:0.8.0-pg16
  4. UI           when files under apps/lighthouse_demo/web changed: tsc, npm run lint (no errors), Prettier
                  (npm run format:check), the UI unit tests (npm test), npm run build, and the API types the build
                  regenerates from openapi.json are committed

At the end it prints a summary to paste into the pull request's *How it was tested*. Exit code 0 only when
every check passed. Local only: it never touches a Databricks workspace. `BASE_BRANCH` overrides the base.
"""

from __future__ import annotations

import argparse
import os
import re
import socket
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "apps" / "lighthouse_demo" / "web"
WEB_PREFIX = "apps/lighthouse_demo/web/"
DEFAULT_PG_URL = "postgresql+psycopg://lighthouse:lighthouse-local-only@127.0.0.1:5434/lighthouse"  # compose default
PROTECTED = ("dev", "main", "master")


def base_branch() -> str:
    """The branch pull requests go into: BASE_BRANCH, else the remote's default branch, else dev."""
    if os.environ.get("BASE_BRANCH"):
        return os.environ["BASE_BRANCH"]
    head = run(["git", "symbolic-ref", "--short", "refs/remotes/origin/HEAD"]).stdout.strip()
    return head.split("/", 1)[1] if head.startswith("origin/") else "dev"


@dataclass
class Result:
    name: str
    ok: bool
    detail: str
    skipped: bool = False

    @property
    def mark(self) -> str:
        return "⏭️" if self.skipped else ("✅" if self.ok else "❌")


def run(cmd: list[str], *, cwd: Path = ROOT, env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=cwd, env=env, text=True, capture_output=True, stdin=subprocess.DEVNULL)


def python() -> str:
    """The clone's .venv (in a git worktree: the main clone's), else the running interpreter."""
    common = run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"]).stdout.strip()
    for root in (ROOT, Path(common).parent if common else ROOT):
        venv = root / ".venv" / "bin" / "python"
        if venv.exists():
            return str(venv)
    return sys.executable


def ui_changed(files: list[str]) -> bool:
    return any(f.startswith(WEB_PREFIX) for f in files)


def pytest_counts(output: str) -> str:
    """The closing line of pytest, e.g. '1695 passed, 1 skipped'."""
    found = re.findall(
        r"(\d+ (?:passed|failed|errors?|skipped|xfailed|xpassed))",
        output.strip().splitlines()[-1] if output.strip() else "",
    )
    return ", ".join(found) or "no result"


def postgres_reachable(url: str) -> bool:
    parsed = urlparse(url.replace("+psycopg", ""))
    try:
        with socket.create_connection((parsed.hostname or "127.0.0.1", parsed.port or 5432), timeout=3):
            return True
    except OSError:
        return False


def summary(results: list[Result], sha: str, branch: str) -> str:
    lines = [f"Checked with `python3 scripts/check_before_pr.py` on `{branch}` at {sha}:"]
    lines += [f"- {r.mark} {r.name}: {r.detail}" for r in results]
    lines.append("- Not run: Databricks (checks on this machine and CI only)")
    return "\n".join(lines)


def check_branch() -> tuple[Result, list[str], str, str]:
    branch = run(["git", "rev-parse", "--abbrev-ref", "HEAD"]).stdout.strip()
    sha = run(["git", "rev-parse", "--short", "HEAD"]).stdout.strip()
    base = base_branch()
    run(["git", "fetch", "-q", "origin", base])
    fork = run(["git", "merge-base", "HEAD", f"origin/{base}"]).stdout.strip()
    files = [f for f in run(["git", "diff", "--name-only", fork]).stdout.splitlines() if f]
    files += [f for f in run(["git", "ls-files", "--others", "--exclude-standard"]).stdout.splitlines() if f]
    if branch in PROTECTED or branch == base:
        return (
            Result("Branch", False, f"you are on `{branch}`: work on a `feat/`, `fix/` or `docs/` branch"),
            files,
            sha,
            branch,
        )
    merge = run(["git", "merge-tree", "--write-tree", "--name-only", "HEAD", f"origin/{base}"])
    if merge.returncode != 0:
        clash = [
            line for line in merge.stdout.splitlines()[1:] if line and not line.startswith(("Auto-merging", "CONFLICT"))
        ]
        return (
            Result(
                "Branch",
                False,
                f"conflicts with `origin/{base}` in "
                + ", ".join(sorted(set(clash))[:5])
                + f": merge `origin/{base}` and keep both sides of the backlog file",
            ),
            files,
            sha,
            branch,
        )
    behind = run(["git", "rev-list", "--count", f"HEAD..origin/{base}"]).stdout.strip() or "0"
    dirty = bool(run(["git", "status", "--porcelain"]).stdout.strip())
    note = f"{len(files)} files changed against `{base}`; {behind} commits behind `{base}`, merges cleanly"
    return (
        Result("Branch", True, note + ("; **uncommitted changes**: commit them" if dirty else "")),
        files,
        sha,
        branch,
    )


def check_ruff() -> Result:
    out = run([python(), "-m", "ruff", "check", "."])
    return Result(
        "ruff", out.returncode == 0, "no findings" if out.returncode == 0 else (out.stdout + out.stderr).strip()[-400:]
    )


def check_ruff_format() -> Result:
    out = run([python(), "-m", "ruff", "format", "--check", "."])
    return Result(
        "ruff format",
        out.returncode == 0,
        "formatted" if out.returncode == 0 else "run `ruff format .`: " + (out.stdout + out.stderr).strip()[-300:],
    )


def parallel_args() -> list[str]:
    """Run the test files side by side when pytest-xdist is installed (X-102). A file stays on one worker: its
    tests may share what it sets up (the Postgres platform tests share one schema)."""
    return ["-n", "auto", "--dist", "loadfile"] if run([python(), "-c", "import xdist"]).returncode == 0 else []


def check_pytest(pg_url: str | None) -> Result:
    if pg_url is None:  # --no-postgres: the platform tests skip themselves
        env = {k: v for k, v in os.environ.items() if k != "LIGHTHOUSE_TEST_PG_URL"} | {"PYTHONPATH": str(ROOT / "src")}
        out = run([python(), "-m", "pytest", "-q", "-p", "no:cacheprovider", *parallel_args()], env=env)
        counts = pytest_counts(out.stdout)
        if out.returncode != 0:
            failed = [line for line in out.stdout.splitlines() if line.startswith(("FAILED", "ERROR "))][:8]
            return Result(
                "pytest (without Postgres)", False, counts + "\n  " + "\n  ".join(failed or [out.stdout[-400:]])
            )
        return Result("pytest (without Postgres)", True, counts)
    if not postgres_reachable(pg_url):
        return Result(
            "pytest",
            False,
            f"no Postgres at {urlparse(pg_url).hostname}:{urlparse(pg_url).port}: start one (see the top of this script) or set LIGHTHOUSE_TEST_PG_URL",
        )
    env = {**os.environ, "LIGHTHOUSE_TEST_PG_URL": pg_url, "PYTHONPATH": str(ROOT / "src")}
    out = run([python(), "-m", "pytest", "-q", "-p", "no:cacheprovider", *parallel_args()], env=env)
    counts = pytest_counts(out.stdout)
    if out.returncode != 0:
        failed = [line for line in out.stdout.splitlines() if line.startswith(("FAILED", "ERROR "))][:8]
        failed = failed or [(out.stdout + out.stderr).strip()[-400:]]  # e.g. pytest not installed
        return Result("pytest (Postgres included)", False, counts + "\n  " + "\n  ".join(failed))
    return Result("pytest (Postgres included)", True, counts)


def check_ui() -> list[Result]:
    if not (WEB / "node_modules").exists():
        return [Result("UI", False, "no node_modules: run `npm ci` in apps/lighthouse_demo/web")]
    results = []
    for name, cmd in (
        ("tsc", ["npx", "tsc", "--noEmit", "-p", "."]),
        ("UI lint", ["npm", "run", "-s", "lint"]),
        ("UI format", ["npm", "run", "-s", "format:check"]),
        ("UI tests", ["npm", "test", "--silent"]),
        ("UI build", ["npm", "run", "-s", "build"]),
    ):
        out = run(cmd, cwd=WEB)
        text = (out.stdout + out.stderr).strip()
        problems = re.search(r"\((\d+) errors?, (\d+) warnings?\)", text)
        detail = (
            f"{problems.group(1)} errors, {problems.group(2)} warnings"
            if problems
            else ("ok" if out.returncode == 0 else text[-400:])
        )
        results.append(Result(name, out.returncode == 0, detail))
    # The build regenerates the API types from openapi.json (Q12): a change it makes was not committed.
    stale = run(["git", "status", "--porcelain", "--", "src/generated"], cwd=WEB).stdout.strip()
    results.append(
        Result(
            "API types",
            not stale,
            "match openapi.json"
            if not stale
            else "src/generated/openapi.ts changed when built from openapi.json: commit it",
        )
    )
    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--no-ui", action="store_true", help="skip the UI checks")
    parser.add_argument(
        "--no-postgres", action="store_true", help="no Postgres here: skip the Postgres platform tests (CI runs them)"
    )
    args = parser.parse_args(argv)
    pg_url = os.environ.get("LIGHTHOUSE_TEST_PG_URL") or DEFAULT_PG_URL
    branch_result, files, sha, branch = check_branch()
    results = [branch_result]
    print(f"[{'ok' if branch_result.ok else 'FAIL'}] {branch_result.name}: {branch_result.detail}", flush=True)
    steps = [check_ruff, check_ruff_format, lambda: check_pytest(None if args.no_postgres else pg_url)]
    for fn in steps:
        r = fn()
        results.append(r)
        print(f"[{'ok' if r.ok else 'FAIL'}] {r.name}: {r.detail}", flush=True)
    if args.no_postgres:
        results.append(
            Result(
                "Postgres platform tests", True, "skipped here (--no-postgres); CI's `test` job runs them", skipped=True
            )
        )
    if ui_changed(files) and not args.no_ui:
        for r in check_ui():
            results.append(r)
            print(f"[{'ok' if r.ok else 'FAIL'}] {r.name}: {r.detail}", flush=True)
    else:
        results.append(Result("UI", True, "skipped: no UI files changed" if not args.no_ui else "skipped (--no-ui)"))
    print("\n" + summary(results, sha, branch))
    passed = all(r.ok for r in results)
    print("\nReady for review." if passed else "\nNot ready: fix the ❌ items, then run this again.")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
