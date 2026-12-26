"""Build the hand-over zip for a client workspace (ADR-024): the committed code plus the seed pack.

The zip is made from a git commit (default HEAD), so it holds exactly what was reviewed; local
state (.env, .venv, mlruns, .databricks) never enters it. The web UI (``web/dist``, gitignored) is
built here with ``npm run build`` from the UI source, which must equal the commit (no local edits);
``--skip-ui-build`` reuses an existing build.

Nothing internal goes to the client: the zip holds only what is needed to set up and run the platform.
- **Allow-list** (``SHIP``): source, config, notebooks, bundle, synthetic data and seed pack, tests, the
  app (with its built UI), the CLI scripts and ``docs/deployment-runbook.md``. Anything else is left out
  by default, so a new top-level file or doc never reaches a client unless it is added here.
- **Left out inside the allowed folders** (``EXCLUDE``): developer and demo tooling (``demo_env.py``,
  ``seed_ui_demo.py``, ``run_local.sh``, the demo fallback screenshots), the local-only meeting-summariser
  experiments and their tests, and this builder with its test.
- **Never shipped:** the engineering rules and team workflow (``CLAUDE.md``), the ledger, specs and plans,
  demo scripts and mocks, every other doc, the READMEs (replaced by ``RELEASE_NOTES.md``), the local stack
  (``docker-compose.yml``, ``kong/``, ``.env.example``), repository files (LICENSE, .git*, .github), and
  images or videos outside the app's own assets (screenshots taken during testing).
- **Rewritten** (text files and the built UI): references to documents that are not shipped become
  "internal documentation"; the git clone URL becomes a placeholder.
- Seed pack (``seed/demo``): every person field (reviewer, changed_by, approval tags, ...) becomes the
  seed placeholder, imported as ``lighthouse-seed``. The repository copy keeps the names.
- ``RELEASE_NOTES.md`` at the root names the version, the commit and the setup steps.
- **Copilot kit** (``handover/copilot/``, X-52): its files go to the zip's root (``AGENTS.md``, ``.github/`` with
  skills, workflows and the pull request template, ``docs/backlog.md``, ``docs/kpis.md``, ``docs/decision-log.md``,
  ``.gitignore``), scanned like everything else.
- A final scan fails the build (and removes the zip) on: a file outside the allow-list, an image or video,
  e-mail addresses outside example domains, workspace hosts, developer machine paths, assistant
  attribution, internal planning terms (ledger, Work board, specs, team roles), and every ``--deny``
  term (pass people's names, the repository account and workspace IDs on the command line: they must
  never be written into this repository). Binary files are skipped by the content scan.

    python scripts/build_handover.py --version v3 --deny "<name>" --deny "<name>"
    # -> ~/Downloads/lighthouse-poc-v9.zip

The client developer then follows docs/deployment-runbook.md: unzip, open notebooks/00_workspace_setup,
run its steps (access check first; demo data last).
"""

import argparse
import io
import json
import re
import subprocess
import sys
import zipfile
from datetime import date
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "src"))
NAME = "lighthouse-poc"  # the zip and its folder (X-72); the repository keeps its own name
SHIP = (
    "src/",
    "config/",
    "notebooks/",
    "resources/",
    "data/",
    "samples/",
    "seed/",
    "prompts/",
    "tests/",
    "apps/lighthouse_demo/",
    "scripts/",
    "databricks.yml",
    "app.yaml",
    "pyproject.toml",
    "requirements.txt",
    "docs/deployment-runbook.md",
)
EXCLUDE = (
    "apps/lighthouse_demo/fallback/",
    "apps/lighthouse_demo/run_local.sh",
    "apps/lighthouse_demo/README.md",
    "scripts/build_handover.py",
    "scripts/demo_env.py",
    "scripts/seed_ui_demo.py",
    "scripts/setup_local.py",
    "docker/",
    "tests/test_setup_local.py",
    "tests/test_demo_env_warmup.py",  # tests demo_env.py, which is not shipped
    "scripts/kit_sync_check.py",
    "scripts/gitlab_pr_ready.py",  # GL4: the team's own GitLab pipeline
    "tests/test_agent_kits.py",  # our own kit sync (X-52)
    "scripts/ledger.py",
    "tests/test_ledger_tool.py",  # our team ledger (X-60)
    "scripts/spike_pgqueuer.py",
    "tests/test_spike_pgqueuer.py",  # developer spike (Q0)
    "scripts/meeting_summariser_iterate.py",
    "scripts/meeting_summary_format_judge.py",
    "tests/test_meeting_summariser_iterate.py",
    "tests/test_meeting_summary_format_judge.py",
    "tests/test_build_handover.py",
    "tests/test_handover.py",
    "doctor-out/",
)  # doctor output names the workspace: never shipped
MEDIA = (
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".webp",
    ".bmp",
    ".tif",
    ".tiff",
    ".heic",
    ".svg",
    ".ico",
    ".mp4",
    ".mov",
    ".webm",
    ".avi",
    ".pdf",
)
MEDIA_ALLOWED = (
    "apps/lighthouse_demo/web/public/",
    "apps/lighthouse_demo/web/src/assets/",
    "apps/lighthouse_demo/web/dist/",
)  # the app's own icons and assets only
GENERATED = ("RELEASE_NOTES.md",)
KIT = "handover/copilot/"  # the client's agent kit (X-52): AGENTS.md, .github (skills, workflows), backlog
DIST = PROJECT / "apps" / "lighthouse_demo" / "web" / "dist"
TEXT = (
    ".md",
    ".py",
    ".yaml",
    ".yml",
    ".toml",
    ".txt",
    ".json",
    ".jsonl",
    ".sh",
    ".ps1",
    ".html",
    ".tsx",
    ".ts",
    ".js",
    ".css",
    ".cfg",
    ".ini",
    ".sql",
    ".example",
)
SHIPPED_DOCS = ("deployment-runbook.md", "backlog.md", "kpis.md", "decision-log.md", "databricks-with-copilot.md")
REWRITES = (  # (pattern, replacement), applied to text files in order
    (re.compile(r"https://github\.com/[\w.-]+/lighthouse-claim-settlement-poc(\.git)?"), "<repository URL>"),
    (
        re.compile(
            r"\[([^\]]+)\]\((?:\.\./)?(?:docs/)?(?!(?:%s)\b)[\w./-]+\.(?:md|html)(?:#[\w-]*)?(?:, \"[^\"]*\")?\)"
            % "|".join(re.escape(d) for d in SHIPPED_DOCS)
        ),
        r"\1",
    ),  # [text](unshipped.md) -> text
    (re.compile(r"`?CLAUDE(?:_HANDOFF)?\.md`?"), "internal documentation"),
    (
        re.compile(r"`?docs/(?!(?:%s)\b)[\w./-]+\.(?:md|html)`?" % "|".join(re.escape(d) for d in SHIPPED_DOCS)),
        "internal documentation",
    ),
    (re.compile(r" \(locally: python3? scripts/setup_local\.py\)"), ""),
    (
        re.compile(r"`?(?:apps/lighthouse_demo/run_local\.sh|scripts/(?:demo_env|seed_ui_demo|setup_local)\.py)`?"),
        "local tooling",
    ),
    (re.compile(r",? ?or run `python local tooling up` locally"), ""),
    (re.compile(r"\bspec-[a-z0-9-]+-v\d+\b(?:\.md)?"), "internal plan"),
    (re.compile(r"(?:/private)?/var/folders/[\w.-]+/[\w.-]+/T/"), "<temp>/"),  # a developer's temp folder (seed runs)
)
EXAMPLE_DOMAINS = ("example.com", "example.org", "corp.example", "client.example", "corp.com", "x.com", "b.com")
SCAN = (
    (re.compile(rb"[A-Za-z0-9._%+-]+@([A-Za-z0-9.-]+\.[A-Za-z]{2,})"), "e-mail address"),
    (
        re.compile(rb"dbc-[0-9a-f]{8}-[0-9a-f]{4}\.cloud\.databricks\.com|[\w-]+-\d{8,}\.[\w.]*databricksapps\.com"),
        "workspace host",
    ),
    (
        re.compile(
            rb"co-authored-by|generated with \[?claude|claude code|anthropic\.com|CLAUDE\.md|CLAUDE_HANDOFF|\.claude/",
            re.IGNORECASE,
        ),
        "assistant reference",
    ),
    (
        re.compile(
            rb"(?<![Ww]orkspace)/Users/[A-Za-z][\w.-]+/|/home/[a-z][\w-]*/|[A-Za-z]:\\\\?Users\\\\?[A-Za-z]|/private/tmp/|/var/folders/"
        ),
        "developer machine path",
    ),
    (
        re.compile(
            rb"docs/ledger|work board|spec-workspace|docs/spec-|\bSDE3\b|\bDevOpsTL\b|\bFSD(?:TL)?\b|team workflow|engineering-guide",
            re.IGNORECASE,
        ),
        "internal planning reference",
    ),
)


def shipped(path: str) -> bool:
    """True if a repository file goes into the client zip (allow-list, then exclusions, then no media)."""
    if not any(path == p or (p.endswith("/") and path.startswith(p)) for p in SHIP):
        return False
    if any(path == p or (p.endswith("/") and path.startswith(p)) for p in EXCLUDE):
        return False
    if path.rsplit("/", 1)[-1] == "CLAUDE.md":  # a module's assistant pointer (Q12); its AGENTS.md ships
        return False
    return not path.lower().endswith(MEDIA) or path.startswith(MEDIA_ALLOWED)


def rewrite(text: str) -> str:
    for pattern, replacement in REWRITES:
        text = pattern.sub(replacement, text)
    return text


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=PROJECT, capture_output=True, text=True, check=True).stdout.strip()


def _without_people(name: str, data: bytes) -> bytes:
    """Person fields of a seed file -> the seed placeholder (zip only; the repository keeps them)."""
    from lighthouse_poc.platform.seed_pack import without_people

    if name.endswith(".jsonl"):
        lines = [
            json.dumps(without_people(json.loads(line)), sort_keys=True, ensure_ascii=False)
            for line in data.decode("utf-8").splitlines()
            if line.strip()
        ]
        return ("".join(line + "\n" for line in lines)).encode("utf-8")
    return (json.dumps(without_people(json.loads(data)), indent=1, sort_keys=True, ensure_ascii=False) + "\n").encode()


def cleaned(name: str, data: bytes) -> bytes:
    """A repository file as the client gets it."""
    if name.startswith("seed/") and name.endswith((".json", ".jsonl")):
        data = _without_people(name, data)
    if name.endswith(TEXT) or "." not in name.rsplit("/", 1)[-1]:
        try:
            data = rewrite(data.decode("utf-8")).encode("utf-8")
        except UnicodeDecodeError:
            pass
    return data


def release_notes(version: str, commit: str, counts: dict) -> str:
    return f"""# Lighthouse POC: release {version}

Release {version}, {date.today().isoformat()}, commit `{commit}`. Synthetic data only; a human claims
examiner makes every decision.

## Set up a workspace

Follow `docs/deployment-runbook.md` (route B: workspace UI and notebooks only).

1. Upload and unzip this folder into the workspace (runbook B1).
2. Notebook `notebooks/00_workspace_setup`, step 0b **access check**: it lists everything the setup
   needs that is missing, with the exact request for the workspace administrator, and stops until
   nothing is MISSING. Send that list to the administrator, then re-run the cell.
3. Steps 1-2: platform (schemas, synthetic claims, model catalog, knowledge base, Vector Search),
   Genie space.
4. Lakebase project `lighthouse-demo` and the `vector` extension (runbook A7, manual).
5. Deploy the bundle (Deployments panel, target `dev`).
6. Steps 3-4: app grants, **Lakebase access for the app** (step 3b), then **demo data** from `seed/demo`.
7. Start the app (notebook `06_demo_app_controls`) and share it.

## What is new in this release

**Before you upgrade from the previous release (v10)**

- Three new platform revisions, 0039 to 0041: the tables of the model register (empty until filled, and not read while the
  profile's `model_register.mode` is `off`, the default), the tables for assessing a model (the starter parameters are
  inserted; nothing else until someone starts an assessment) and the tables for replacing a model (empty until a developer
  starts an upgrade). Apply them (runbook *Upgrade*) with or before this code. From a
  release before v10, apply 0038 first.
- The app needs `databricks-sdk` 0.95 or later, `opentelemetry-api` and `opentelemetry-sdk` 1.30 or later and
  `pgqueuer` (all in `requirements.txt`).
- **Keep your own settings** (`config/workspace.yaml` and `config/environments/<env>.local.yaml`), your Lakebase
  settings among them.
- **Log lines changed** to the OpenTelemetry log data model. Anything that reads the old keys needs updating: the
  time is `timestamp`, the event name is `body`, the level is `severity_text`, fields are under `attributes`
  (ours as `lighthouse.<name>`), and lines of one request or job share a `trace_id`.

**Changes**

- **Model register**: which models may be used, kept in the app with history (Model Management, Register). It checks
  nothing until `model_register.mode` is `warn` or `enforce`; the default is `off`. The runbook says how to bring it into
  an environment.
- **Lakebase setup check**: `lighthouse platform lakebase check` reads the project, endpoint, database, the app's
  role and the `vector` extension, and changes nothing. An autoscaling project can optionally be bound to the app
  (`bind_as_app_resource: postgres`); the default stays as before.
- **Stronger non-decision guardrail**: more wordings of a coverage or payment decision are removed from the Claims
  Copilot's answers. A check of wording cannot catch every phrasing, so the human review stays.
- **Faster pages**: fewer warehouse and prompt registry calls, and Home loads its main cards first. The prompt list
  and review queue may show an older copy once after five minutes, while they reload; decisions are checked fresh.
- **Open tabs** wait for job updates instead of asking repeatedly. Access removed from an idle tab takes effect
  within a minute.
- **Background jobs that survive a restart** (optional, off by default): runbook A7b. Signed in,
  `/api/health/deep` names the queue in use under `job_queue`.
- **Agents**: the shared agent code is free of claims wording; the Claims Copilot brings its own rules.

## Check conversations on Lakebase

1. The app needs `LIGHTHOUSE_SESSION_STORE=lakebase`, `LIGHTHOUSE_LAKEBASE_INSTANCE` (the project's name),
   `LIGHTHOUSE_LAKEBASE_BRANCH` (default `production`) and `LIGHTHOUSE_LAKEBASE_DATABASE` (default
   `databricks_postgres`). A deployment tool that keeps an app's earlier settings may not pass them: check them in the
   app's environment.
2. The app signs in with OAuth as its own service principal: no database password or secret goes into its settings.
   Its Postgres role must be that service principal's (the role's name is its client ID), of the OAuth kind, not a
   native password role. Leave `PGUSER` unset, or set it to that client ID.
3. Give the role its rights (`lighthouse platform lakebase grant-app --app <app>` reports; `--apply` does it; or
   notebook 00 step 3b). A role that already exists is kept and gets only what is missing. The project's owner
   creates the `vector` extension once in that database.
4. Restart the app, sign in and open `/api/health/deep`. In `conversation_store`, `in_use: lakebase` and
   `fallback: false` mean it works. Otherwise `step` and `reason` name what failed: project, endpoint, credential,
   connection, role, database, schema or extension. `cache_fallback` means conversations are fine and only the
   semantic cache runs in memory.
5. Start a conversation, restart the app and check that it is still there.

- Earlier releases: organizations and people, the superadmin, people files, moving a person, demo data in
  `seed/demo`, the access check, the Claims Copilot, portability (Postgres as a second target).

## Working with GitHub Copilot

The repository comes ready for Copilot (agent mode in the editor, Copilot CLI, the cloud agent, code review):

- `AGENTS.md`: the product's limits, the engineering rules and how work is planned, reviewed and merged.
- `docs/backlog.md`: who has which item; replace the example row with your first items. `docs/kpis.md` and
  `docs/decision-log.md` start empty.
- `.github/skills/`: `plan-work` (brainstorm, then spec, plan and backlog rows), `next-item`, `build-item` (with its rules `checklist.md`), `ready-for-review`, `review-pr`,
  `after-merge`, and `databricks-setup` (set up, upgrade or check the platform on Databricks, read-only checks
  first, asking before each step that creates something). In agent chat, ask e.g. "start the next item",
  "review pull request 12" or "set up the platform on Databricks".
- `docs/databricks-with-copilot.md`: the Databricks setup for Copilot (Unity Catalog, MLflow, Lakebase, the app,
  serving endpoints without Kong; what an agent may do alone; Kong later). Machines without Docker run
  `python3 scripts/check_before_pr.py --no-postgres`; CI runs the Postgres tests.
- `python3 scripts/check_before_pr.py`: every check before review (conflicts, ruff, the full tests with the Postgres
  platform tests, UI); paste its summary into the pull request.
- Workflows: `ci.yml` (`test`), `pr-ready.yml` (description and backlog row), `copilot-setup-steps.yml` (the cloud
  agent's Python, UI packages and Postgres). After the first push, make `test` and `pr-ready` required checks on
  the default branch, and require one approving review.

## Reporting issues

For each failing step send: the notebook and cell (or command), the printed report lines (OK / FAIL /
MISSING / SKIPPED), and the reference shown in any error notice in the app.
"""


def kit_target(path: str) -> str | None:
    """Where a file of the Copilot kit goes in the zip (``handover/copilot/AGENTS.md`` -> ``AGENTS.md``)."""
    return path[len(KIT) :] if path.startswith(KIT) and len(path) > len(KIT) else None


def scan(archive: zipfile.ZipFile, deny: list[str], kit: frozenset[str] = frozenset()) -> list[str]:
    deny_re = [re.compile(re.escape(term.encode()), re.IGNORECASE) for term in deny if term.strip()]
    found = []
    for name in archive.namelist():
        path = name.split("/", 1)[1] if name.startswith(f"{NAME}/") else name
        if path.lower().endswith(MEDIA) and not path.startswith(MEDIA_ALLOWED):
            found.append(f"{name}: image or video")
        elif not (path in GENERATED or path in kit or shipped(path)):
            found.append(f"{name}: not on the client allow-list")
        if "/doctor-out/" in f"/{name}" or name.endswith("workspace.suggested.yaml"):
            found.append(f"{name}: doctor output (names the workspace)")
        data = archive.read(name)
        if not name.endswith(TEXT) and b"\0" in data[:4096]:
            data = b""  # binary (images): names are checked, not bytes
        for pattern, label in SCAN:
            for match in pattern.finditer(data):
                if label == "e-mail address" and match.group(1).decode().lower().endswith(EXAMPLE_DOMAINS):
                    continue
                found.append(f"{name}: {label} {match.group(0)[:40]!r}")
                break
        for pattern in deny_re:
            if pattern.search(data):
                found.append(f"{name}: denied term")
    return found


def build(
    out: Path, ref: str = "HEAD", build_ui: bool = True, version: str = "v4", deny: list[str] | None = None
) -> dict:
    if not _git("ls-tree", "-r", "--name-only", ref, "seed/demo/manifest.json"):
        raise SystemExit(
            f"seed/demo is not committed at {ref}: run `lighthouse --profile databricks platform seed "
            "export --dir seed/demo` and commit it first"
        )
    web = DIST.parent
    if subprocess.run(["git", "diff", "--quiet", ref, "--", "apps/lighthouse_demo/web"], cwd=PROJECT).returncode:
        raise SystemExit(f"apps/lighthouse_demo/web differs from {ref}: commit or stash the UI changes first")
    if build_ui:
        if not (web / "node_modules").exists():
            subprocess.run(["npm", "ci"], cwd=web, check=True)
        subprocess.run(["npm", "run", "build"], cwd=web, check=True, stdout=subprocess.DEVNULL)
    if not (DIST / "index.html").exists():
        raise SystemExit("apps/lighthouse_demo/web/dist is missing: run without --skip-ui-build")
    commit = _git("rev-parse", "--short", ref)
    files = [f for f in _git("ls-tree", "-r", "--name-only", ref).splitlines() if shipped(f)]
    raw = subprocess.run(
        ["git", "archive", "--format=zip", ref, "--", *files], cwd=PROJECT, capture_output=True, check=True
    ).stdout
    out.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(io.BytesIO(raw)) as source, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as target:
        counts = json.loads(source.read("seed/demo/manifest.json"))["counts"]
        for info in source.infolist():
            if info.is_dir():
                continue
            data = cleaned(info.filename, source.read(info.filename))
            entry = zipfile.ZipInfo(f"{NAME}/{info.filename}", info.date_time)
            entry.external_attr, entry.compress_type = info.external_attr, zipfile.ZIP_DEFLATED
            target.writestr(entry, data)
        target.writestr(f"{NAME}/RELEASE_NOTES.md", release_notes(version, commit, counts))
        kit = frozenset()
        for path in [f for f in _git("ls-tree", "-r", "--name-only", ref, KIT).splitlines() if kit_target(f)]:
            data = subprocess.run(["git", "show", f"{ref}:{path}"], cwd=PROJECT, capture_output=True, check=True).stdout
            target.writestr(f"{NAME}/{kit_target(path)}", cleaned(kit_target(path), data))
            kit |= {kit_target(path)}
        for path in sorted(p for p in DIST.rglob("*") if p.is_file()):
            data = path.read_bytes()
            if path.suffix in TEXT:
                data = rewrite(data.decode("utf-8")).encode("utf-8")
            target.writestr(f"{NAME}/{path.relative_to(PROJECT).as_posix()}", data)
    with zipfile.ZipFile(out) as archive:
        names = archive.namelist()
        found = scan(archive, deny or [], kit)
    if found:
        out.unlink()
        raise SystemExit("Hand-over zip removed; it would contain:\n  " + "\n  ".join(found[:30]))
    return {"zip": str(out), "version": version, "commit": commit, "files": len(names), "seed": counts}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--version", default="v4", help="Release label in the file name and notes (default v4)")
    parser.add_argument("--out", help="Zip path (default ~/Downloads/lighthouse-poc-<version>.zip)")
    parser.add_argument("--ref", default="HEAD", help="Git commit, tag or branch to package (default HEAD)")
    parser.add_argument("--skip-ui-build", action="store_true", help="Reuse apps/lighthouse_demo/web/dist as it is")
    parser.add_argument(
        "--deny",
        action="append",
        default=[],
        metavar="TERM",
        help="Fail if this text appears anywhere in the zip (people's names; repeatable)",
    )
    args = parser.parse_args()
    out = Path(args.out).expanduser() if args.out else Path.home() / "Downloads" / f"{NAME}-{args.version}.zip"
    print(
        json.dumps(
            build(out, args.ref, build_ui=not args.skip_ui_build, version=args.version, deny=args.deny), indent=2
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
