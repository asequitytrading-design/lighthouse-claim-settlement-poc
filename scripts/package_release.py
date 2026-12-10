#!/usr/bin/env python3
"""Build the zip you carry to the client VM: ``python scripts/package_release.py [--env dev]``.

Includes every tracked or new, non-ignored file plus the built UI (apps/lighthouse_demo/web/dist, when it
exists), and a RELEASE.txt with the commit, environment and time. Refuses to build when the generated
files do not match the chosen environment (run ``python scripts/lh_env.py --env dev render`` first), so a
zip can never carry the values of another environment. Writes dist-release/lighthouse-<env>-<sha>.zip.
"""
from __future__ import annotations

import argparse
import subprocess
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
import os  # noqa: E402

os.environ.pop("DATABRICKS_HOST", None)   # the zip never carries a workspace host
import lh_env  # noqa: E402

SKIP_PREFIXES = (".idea/", ".databricks/", "dist-release/", ".lighthouse/")


def git(*args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=ROOT, text=True).strip()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env", default="dev")
    parser.add_argument("--out", default=str(ROOT / "dist-release"))
    args = parser.parse_args()
    try:
        data = lh_env.load_env(args.env)
    except lh_env.EnvError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    if data["runtime"] != "databricks_app":
        print(f"ERROR: {args.env} is a {data['runtime']} environment; package a databricks_app one", file=sys.stderr)
        return 1
    stale = [p for p, c in lh_env.plan(data) if (c is not None and (not p.is_file() or p.read_text(encoding='utf-8') != c))]
    stale = [p for p in stale if ".databricks" not in p.parts]
    if stale:
        print("ERROR: generated files differ from the environment; run `python scripts/lh_env.py "
              f"--env {args.env} render`:\n  " + "\n  ".join(str(p.relative_to(ROOT)) for p in stale), file=sys.stderr)
        return 1
    dist = ROOT / "apps" / "lighthouse_demo" / "web" / "dist"
    index = dist / "index.html"
    assets = sorted((dist / "assets").glob("*")) if (dist / "assets").is_dir() else []
    missing = [a for a in __import__("re").findall(r'(?:src|href)="/(assets/[^"]+)"', index.read_text() if index.is_file() else "")
               if not (dist / a).is_file()]
    if not index.is_file() or not assets or missing:
        print("ERROR: the UI build is missing or incomplete (apps/lighthouse_demo/web/dist). Without it the app "
              "starts API-only. Run: cd apps/lighthouse_demo/web && npm ci && npm run build", file=sys.stderr)
        return 1
    sha = git("rev-parse", "--short", "HEAD")
    dirty = bool(git("status", "--porcelain", "--untracked-files=no"))
    files = [f for f in git("ls-files", "-co", "--exclude-standard").splitlines()
             if f and not f.startswith(SKIP_PREFIXES) and (ROOT / f).is_file()]
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / f"lighthouse-{args.env}-{sha}{'-dirty' if dirty else ''}.zip"
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as zf:
        for f in files:
            zf.write(ROOT / f, f)
        for p in sorted(dist.rglob("*")):
            if p.is_file():
                zf.write(p, p.relative_to(ROOT).as_posix())
        zf.writestr("RELEASE.txt", f"environment: {args.env}\ncommit: {sha}{' (uncommitted changes)' if dirty else ''}\n"
                                   f"built: {datetime.now(timezone.utc).isoformat(timespec='seconds')}\n")
    print(f"{target} ({len(files)} files; UI included: {len(assets)} asset files)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
