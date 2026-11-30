"""Build the hand-over zip for a client workspace (ADR-024): the committed code plus the seed pack.

The zip is made from a git commit (default HEAD), so it holds exactly what was reviewed; local
state (.env, .venv, mlruns, .databricks) never enters it. The web UI (``web/dist``, gitignored) is
built here with ``npm run build`` from the UI source, which must equal the commit (no local edits);
``--skip-ui-build`` reuses an existing build. Left out: LICENSE (personal name), the
internal ledger and the local-only meeting-summariser experiments.

    python scripts/build_handover.py                       # -> ~/Downloads/lighthouse-claim-settlement-poc.zip
    python scripts/build_handover.py --out dist/handover.zip --ref v1.2.0

The developer then follows docs/deployment-runbook.md: unzip, open notebooks/00_workspace_setup,
run its steps (access check first; demo data last).
"""
import argparse
import json
import re
import subprocess
import sys
import zipfile
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
NAME = "lighthouse-claim-settlement-poc"
EXCLUDE = ("LICENSE", "docs/ledger.md", ".github", "scripts/meeting_summariser_iterate.py",
           "scripts/meeting_summary_format_judge.py")
DIST = PROJECT / "apps" / "lighthouse_demo" / "web" / "dist"
EMAIL = re.compile(rb"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def build(out: Path, ref: str = "HEAD", build_ui: bool = True) -> dict:
    tracked = subprocess.run(["git", "ls-tree", "-r", "--name-only", ref, "seed/demo/manifest.json"],
                             cwd=PROJECT, capture_output=True, text=True, check=True).stdout.strip()
    if not tracked:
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
    out.parent.mkdir(parents=True, exist_ok=True)
    pathspec = ["."] + [f":(exclude){p}" for p in EXCLUDE]
    subprocess.run(["git", "archive", "--format=zip", f"--prefix={NAME}/", "-o", str(out), ref, "--", *pathspec],
                   cwd=PROJECT, check=True)
    with zipfile.ZipFile(out, "a", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(p for p in DIST.rglob("*") if p.is_file()):
            archive.write(path, f"{NAME}/{path.relative_to(PROJECT).as_posix()}")
    with zipfile.ZipFile(out) as archive:
        names = archive.namelist()
        found = [n for n in names if n.startswith(f"{NAME}/seed/") and EMAIL.search(archive.read(n))]
        if found:
            out.unlink()
            raise SystemExit(f"seed files contain e-mail addresses, zip removed: {found}")
        counts = json.loads(archive.read(f"{NAME}/seed/demo/manifest.json"))["counts"]
    commit = subprocess.run(["git", "rev-parse", "--short", ref], cwd=PROJECT, capture_output=True, text=True,
                            check=True).stdout.strip()
    return {"zip": str(out), "commit": commit, "files": len(names), "seed": counts}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", default=str(Path.home() / "Downloads" / f"{NAME}.zip"))
    parser.add_argument("--ref", default="HEAD", help="Git commit, tag or branch to package (default HEAD)")
    parser.add_argument("--skip-ui-build", action="store_true", help="Reuse apps/lighthouse_demo/web/dist as it is")
    args = parser.parse_args()
    print(json.dumps(build(Path(args.out).expanduser(), args.ref, build_ui=not args.skip_ui_build), indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
