#!/usr/bin/env python3
"""GitHub check `pr-ready`: a pull request that is ready for review carries proof of its checks.

Fails when a ready (not draft) pull request into the default branch:
  - has no all-✅ summary of `python3 scripts/check_before_pr.py` in its description, or
  - is titled `<item>: ...` but the item's row in the backlog file is not `done #<number>`.

The backlog file is BOARD_FILE (default `docs/backlog.md`): a Markdown table whose first column is the item and
fourth the status. Backlog-only pull requests (`Board: ...` or `Backlog: ...`, changing only the backlog file, or
only files under BOARD_DIR when it is set, e.g. a board folder that also holds log entries),
GitHub reverts (`Revert "..."`) and drafts pass. The label `typo` skips the backlog row, never the summary.

Reads the pull request from the environment (PR_TITLE, PR_BODY, PR_NUMBER, PR_DRAFT, PR_LABELS as a JSON list,
CHANGED_FILES one per line); the workflow passes them as env values, never into the shell command.
PR_NUMBER_MARK is `#` (GitHub, the default) or `!` (GitLab): the row says `done #<n>` or `done !<n>`.
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_BOARD = "docs/backlog.md"
SUMMARY_START = "Checked with `python3 scripts/check_before_pr.py`"
SUMMARY_END = "Not run:"
ITEM = re.compile(r"^(?P<item>[A-Z][A-Za-z]*-?\d+[a-z]?)\s*:")
BOARD_ONLY = ("Board:", "Backlog:")


def summary_problem(body: str) -> str | None:
    start = body.find(SUMMARY_START)
    if start < 0:
        return (
            "the description has no summary of `python3 scripts/check_before_pr.py`: run it on the branch and "
            "paste the block it prints (from 'Checked with' to 'Not run:') into *How it was tested*"
        )
    end = body.find(SUMMARY_END, start)
    block = body[start : end if end > 0 else len(body)]
    if "❌" in block:
        return "the pasted `check_before_pr.py` summary has a ❌: fix it, run the script again, paste the new summary"
    if "✅" not in block:
        return "the pasted `check_before_pr.py` summary shows no passed check: paste the whole block it prints"
    return None


def board_row(board: str, item: str) -> list[str] | None:
    for line in board.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if line.startswith("|") and cells and cells[0] == item:
            return cells
    return None


def problems(
    title: str,
    body: str,
    number: int,
    draft: bool,
    labels: list[str],
    board: str,
    changed: list[str],
    board_file: str = DEFAULT_BOARD,
    board_dir: str | None = None,
    mark: str = "#",
) -> list[str]:
    if draft or title.startswith('Revert "'):
        return []
    if title.startswith(BOARD_ONLY):
        allowed = board_dir.rstrip("/") + "/" if board_dir else None
        other = [f for f in changed if f != board_file and not (allowed and f.startswith(allowed))]
        where = f"files under {allowed}" if allowed else board_file
        return (
            [f"a backlog-only pull request changes {where} only; it also changes: {', '.join(other[:5])}"]
            if other
            else []
        )
    found: list[str] = []
    match = ITEM.match(title)
    if not match:
        found.append("the title is not `<item>: <what changed>` (e.g. `UM2: add people before first sign-in`)")
    elif "typo" not in labels:
        item = match.group("item")
        row = board_row(board, item)
        if row is None:
            found.append(f"item {item} has no row in {board_file}: plan it there first (a backlog-only pull request)")
        elif len(row) < 4 or row[3] != f"done {mark}{number}":
            status = row[3] if len(row) > 3 else "?"
            found.append(
                f"the row of {item} in {board_file} says `{status}`; set it to `done {mark}{number}` in this pull request"
            )
    issue = summary_problem(body or "")
    if issue:
        found.append(issue)
    return found


def main() -> int:
    env = os.environ
    board_file = env.get("BOARD_FILE") or DEFAULT_BOARD
    path = ROOT / board_file
    found = problems(
        env.get("PR_TITLE", ""),
        env.get("PR_BODY", ""),
        int(env.get("PR_NUMBER", "0") or 0),
        env.get("PR_DRAFT", "false") == "true",
        json.loads(env.get("PR_LABELS", "[]") or "[]"),
        path.read_text(encoding="utf-8") if path.exists() else "",
        [f for f in env.get("CHANGED_FILES", "").splitlines() if f],
        board_file,
        env.get("BOARD_DIR") or None,
        env.get("PR_NUMBER_MARK") or "#",
    )
    for p in found:
        print(f"::error::{p}")
    if not found:
        print("Ready for review: check summary present and all ✅; backlog row done (or not needed).")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
