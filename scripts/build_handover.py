"""Build the hand-over zip for a client workspace (ADR-024): the committed code plus the seed pack.

The zip is made from a git commit (default HEAD), so it holds exactly what was reviewed; local
state (.env, .venv, mlruns, .databricks) never enters it. The web UI (``web/dist``, gitignored) is
built here with ``npm run build`` from the UI source, which must equal the commit (no local edits);
``--skip-ui-build`` reuses an existing build.

What the client team receives is neutral: no repository tooling, no personal or account references.
- Left out: LICENSE, .gitignore, .github (CI), the internal ledger, assistant instruction files, and
  the local-only meeting-summariser experiments and their tests.
- The engineering rules ship as ``docs/engineering-guide.md``; references are rewritten to it and the
  git clone URL becomes a placeholder.
- Seed pack (``seed/demo``): every person field (reviewer, changed_by, approval tags, ...) becomes the
  seed placeholder, imported as ``lighthouse-seed``. The repository copy keeps the names.
- ``RELEASE_NOTES.md`` at the root names the version, the commit and the setup steps.
- A final scan fails the build (and removes the zip) on e-mail addresses outside example domains,
  workspace hosts, assistant attribution, and every ``--deny`` term (pass people's names, the
  repository account and workspace IDs on the command line: they must never be written into this
  repository). Binary files are skipped by the content scan.

    python scripts/build_handover.py --version v2 --deny "<name>" --deny "<name>"
    # -> ~/Downloads/lighthouse-claim-settlement-poc-v2.zip

The developer then follows docs/deployment-runbook.md: unzip, open notebooks/00_workspace_setup,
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
NAME = "lighthouse-claim-settlement-poc"
EXCLUDE = ("LICENSE", ".gitignore", ".github", "docs/ledger.md", "CLAUDE.md", "CLAUDE_HANDOFF.md",
           "scripts/meeting_summariser_iterate.py", "scripts/meeting_summary_format_judge.py",
           "tests/test_meeting_summariser_iterate.py", "tests/test_meeting_summary_format_judge.py",
           "scripts/build_handover.py", "doctor-out",          # doctor output names the workspace: never shipped
           "docs/superpowers")                          # internal design and plan documents (like the ledger)
GUIDE_SOURCE, GUIDE = "CLAUDE.md", "docs/engineering-guide.md"
DIST = PROJECT / "apps" / "lighthouse_demo" / "web" / "dist"
TEXT = (".md", ".py", ".yaml", ".yml", ".toml", ".txt", ".json", ".jsonl", ".sh", ".ps1", ".html", ".tsx",
        ".ts", ".cfg", ".ini", ".sql", ".example")
REWRITES = (                                        # (pattern, replacement), applied to text files in order
    (re.compile(r"\]\(\.\./CLAUDE\.md\)"), "](engineering-guide.md)"),
    (re.compile(r"\]\(CLAUDE\.md\)"), "](docs/engineering-guide.md)"),
    (re.compile(r"`CLAUDE\.md`"), "`docs/engineering-guide.md`"),
    (re.compile(r"CLAUDE\.md"), "the engineering guide"),
    (re.compile(r"Progress, environment state and open actions: \[docs/ledger\.md\]\(docs/ledger\.md\)\."),
     "Version and setup steps: [RELEASE_NOTES.md](RELEASE_NOTES.md)."),
    (re.compile(r"\(docs/ledger\.md(, \"[^\"]*\")?\)"), "(project roadmap)"),
    (re.compile(r"docs/ledger\.md"), "the project roadmap"),
    (re.compile(r"https://github\.com/[\w.-]+/lighthouse-claim-settlement-poc(\.git)?"), "<repository URL>"),
)
EXAMPLE_DOMAINS = ("example.com", "example.org", "corp.example", "client.example", "corp.com", "x.com", "b.com")
SCAN = (
    (re.compile(rb"[A-Za-z0-9._%+-]+@([A-Za-z0-9.-]+\.[A-Za-z]{2,})"), "e-mail address"),
    (re.compile(rb"dbc-[0-9a-f]{8}-[0-9a-f]{4}\.cloud\.databricks\.com|[\w-]+-\d{8,}\.[\w.]*databricksapps\.com"), "workspace host"),
    (re.compile(rb"co-authored-by|generated with \[?claude|claude code|anthropic\.com|CLAUDE\.md|CLAUDE_HANDOFF",
                re.IGNORECASE), "assistant reference"),
)


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=PROJECT, capture_output=True, text=True, check=True).stdout.strip()


def _without_people(name: str, data: bytes) -> bytes:
    """Person fields of a seed file -> the seed placeholder (zip only; the repository keeps them)."""
    from lighthouse_poc.platform.seed_pack import without_people
    if name.endswith(".jsonl"):
        lines = [json.dumps(without_people(json.loads(line)), sort_keys=True, ensure_ascii=False)
                 for line in data.decode("utf-8").splitlines() if line.strip()]
        return ("".join(line + "\n" for line in lines)).encode("utf-8")
    return (json.dumps(without_people(json.loads(data)), indent=1, sort_keys=True, ensure_ascii=False) + "\n").encode()


def release_notes(version: str, commit: str, counts: dict) -> str:
    return f"""# Lighthouse claims platform: release {version}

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
6. Steps 3-4: app grants, then **demo data** from `seed/demo`.
7. Start the app (notebook `06_demo_app_controls`) and share it.

## What is new in this release

- **Demo data ships with the code** (`seed/demo`): prompts with every version and the published
  version, evaluation datasets with their version history, evaluation runs and case results, release
  decisions and app settings; the app shows them right after the setup. Contents:
  `{json.dumps(counts)}`. Reviewers appear as `lighthouse-seed`; usage history is imported only with
  `--include-usage`.
- **Access check** before the setup (step 0b, `lighthouse platform access-check`).
- **Claims Copilot**: searches the guidance before it answers "I do not have this information".
- **Platform**: prompt registry, evaluations, datasets with versions and compare, playground, usage
  dashboard; one button style and polite error notices in the app; pagination on every list.
- **Portability**: platform SQL through one dialect module and dialect-aware migrations (Postgres
  proven as a second target); see `docs/portability.md`.
- Engineering rules: `docs/engineering-guide.md`. Decisions: `docs/decisions.md`.

## Reporting issues

For each failing step send: the notebook and cell (or command), the printed report lines (OK / FAIL /
MISSING / SKIPPED), and the reference shown in any error notice in the app.
"""


def scan(archive: zipfile.ZipFile, deny: list[str]) -> list[str]:
    deny_re = [re.compile(re.escape(term.encode()), re.IGNORECASE) for term in deny if term.strip()]
    found = []
    for name in archive.namelist():
        if "/doctor-out/" in f"/{name}" or name.endswith("workspace.suggested.yaml"):
            found.append(f"{name}: doctor output (names the workspace)")
        data = archive.read(name)
        if not name.endswith(TEXT) and b"\0" in data[:4096]:
            data = b""                              # binary (images): names are checked, not bytes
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


def build(out: Path, ref: str = "HEAD", build_ui: bool = True, version: str = "v2",
          deny: list[str] | None = None) -> dict:
    if not _git("ls-tree", "-r", "--name-only", ref, "seed/demo/manifest.json"):
        raise SystemExit(f"seed/demo is not committed at {ref}: run `lighthouse --profile databricks platform seed "
                         "export --dir seed/demo` and commit it first")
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
    pathspec = ["."] + [f":(exclude){p}" for p in EXCLUDE]
    raw = subprocess.run(["git", "archive", "--format=zip", ref, "--", *pathspec], cwd=PROJECT,
                         capture_output=True, check=True).stdout
    guide = subprocess.run(["git", "show", f"{ref}:{GUIDE_SOURCE}"], cwd=PROJECT, capture_output=True,
                           check=True).stdout.decode()
    out.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(io.BytesIO(raw)) as source, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as target:
        counts = json.loads(source.read("seed/demo/manifest.json"))["counts"]
        for info in source.infolist():
            if info.is_dir():
                continue
            data = source.read(info.filename)
            if info.filename.startswith("seed/") and info.filename.endswith((".json", ".jsonl")):
                data = _without_people(info.filename, data)
            if info.filename.endswith(TEXT) or "." not in info.filename.rsplit("/", 1)[-1]:
                try:
                    text = data.decode("utf-8")
                    for pattern, replacement in REWRITES:
                        text = pattern.sub(replacement, text)
                    data = text.encode("utf-8")
                except UnicodeDecodeError:
                    pass
            entry = zipfile.ZipInfo(f"{NAME}/{info.filename}", info.date_time)
            entry.external_attr, entry.compress_type = info.external_attr, zipfile.ZIP_DEFLATED
            target.writestr(entry, data)
        for pattern, replacement in REWRITES:
            guide = pattern.sub(replacement, guide)
        target.writestr(f"{NAME}/{GUIDE}", guide)
        target.writestr(f"{NAME}/RELEASE_NOTES.md", release_notes(version, commit, counts))
        for path in sorted(p for p in DIST.rglob("*") if p.is_file()):
            target.write(path, f"{NAME}/{path.relative_to(PROJECT).as_posix()}")
    with zipfile.ZipFile(out) as archive:
        names = archive.namelist()
        found = scan(archive, deny or [])
    if found:
        out.unlink()
        raise SystemExit("Hand-over zip removed; it would contain:\n  " + "\n  ".join(found[:30]))
    return {"zip": str(out), "version": version, "commit": commit, "files": len(names), "seed": counts}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--version", default="v2", help="Release label in the file name and notes (default v2)")
    parser.add_argument("--out", help="Zip path (default ~/Downloads/lighthouse-claim-settlement-poc-<version>.zip)")
    parser.add_argument("--ref", default="HEAD", help="Git commit, tag or branch to package (default HEAD)")
    parser.add_argument("--skip-ui-build", action="store_true", help="Reuse apps/lighthouse_demo/web/dist as it is")
    parser.add_argument("--deny", action="append", default=[], metavar="TERM",
                        help="Fail if this text appears anywhere in the zip (people's names; repeatable)")
    args = parser.parse_args()
    out = Path(args.out).expanduser() if args.out else Path.home() / "Downloads" / f"{NAME}-{args.version}.zip"
    print(json.dumps(build(out, args.ref, build_ui=not args.skip_ui_build, version=args.version, deny=args.deny),
                     indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
