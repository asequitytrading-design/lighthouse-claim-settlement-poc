#!/usr/bin/env python3
"""GitHub check `pr-ready` (X-51): a pull request into `dev` that is ready for review carries proof of its checks.

Fails when a ready (not draft) pull request into `dev`:
  - has no all-✅ summary of `python3 scripts/check_before_pr.py` in its description, or
  - is titled `<item>: ...` but the item's Work board row (docs/ledger.md on the branch) is not `done #<number>`.

Board-only pull requests (`Board: ...`, changing docs/ledger.md only), GitHub reverts (`Revert "..."`) and drafts
pass. The label `typo` skips the board row (CLAUDE.md: a typo-sized fix skips the board), never the summary.

Reads the pull request from the environment (PR_TITLE, PR_BODY, PR_NUMBER, PR_DRAFT, PR_LABELS as a JSON list,
CHANGED_FILES one per line); the workflow passes them as env values, never into the shell command.
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SUMMARY_START = "Checked with `python3 scripts/check_before_pr.py`"
SUMMARY_END = "Not run:"
ITEM = re.compile(r"^(?P<item>[A-Z][A-Za-z]*-?\d+[a-z]?)\s*:")


def summary_problem(body: str) -> str | None:
    start = body.find(SUMMARY_START)
    if start < 0:
        return ("the description has no summary of `python3 scripts/check_before_pr.py`: run it on the branch and "
                "paste the block it prints (from 'Checked with' to 'Not run:') into *How it was tested*")
    end = body.find(SUMMARY_END, start)
    block = body[start:end if end > 0 else len(body)]
    if "❌" in block:
        return "the pasted `check_before_pr.py` summary has a ❌: fix it, run the script again, paste the new summary"
    if "✅" not in block:
        return "the pasted `check_before_pr.py` summary shows no passed check: paste the whole block it prints"
    return None


def board_row(ledger: str, item: str) -> list[str] | None:
    for line in ledger.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if line.startswith("|") and cells and cells[0] == item:
            return cells
    return None


def problems(title: str, body: str, number: int, draft: bool, labels: list[str], ledger: str,
             changed: list[str]) -> list[str]:
    if draft:
        return []
    if title.startswith('Revert "'):
        return []
    if title.startswith("Board:"):
        other = [f for f in changed if f != "docs/ledger.md"]
        return [f"a board-only pull request changes docs/ledger.md only; it also changes: {', '.join(other[:5])}"] if other else []
    found: list[str] = []
    match = ITEM.match(title)
    if not match:
        found.append("the title is not `<item>: <what changed>` (e.g. `UM2: add people before first sign-in`)")
    elif "typo" not in labels:
        item = match.group("item")
        row = board_row(ledger, item)
        if row is None:
            found.append(f"item {item} has no row on the Work board (docs/ledger.md): plan it first (board-only pull request)")
        elif len(row) < 4 or row[3] != f"done #{number}":
            status = row[3] if len(row) > 3 else "?"
            found.append(f"the board row of {item} says `{status}`; set it to `done #{number}` in this pull request")
    issue = summary_problem(body or "")
    if issue:
        found.append(issue)
    return found


def main() -> int:
    env = os.environ
    found = problems(env.get("PR_TITLE", ""), env.get("PR_BODY", ""), int(env.get("PR_NUMBER", "0") or 0),
                     env.get("PR_DRAFT", "false") == "true", json.loads(env.get("PR_LABELS", "[]") or "[]"),
                     (ROOT / "docs" / "ledger.md").read_text(encoding="utf-8"),
                     [f for f in env.get("CHANGED_FILES", "").splitlines() if f])
    for p in found:
        print(f"::error::{p}")
    if not found:
        print("Ready for review: check summary present and all ✅; board row done (or not needed).")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
