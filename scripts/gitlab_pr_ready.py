#!/usr/bin/env python3
"""The `pr-ready` job on GitLab (GL4): `pr_ready_check` and `kit_sync_check` with GitLab's merge request values.

A draft is told by the title (`Draft: ...`), labels are a comma list and the board row says `done !<n>` (GL-D4).
Marking a merge request ready or editing its description starts no pipeline, so a green check must never come from a
draft: the check is **red for a draft**, and is run again once it is ready. GitLab cuts a long description short in its
variable, so a check summary without its last line is refused and belongs at the top. Never shipped.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import kit_sync_check  # noqa: E402
import pr_ready_check  # noqa: E402

DRAFT = re.compile(r"^\s*(\[draft\]|\(draft\)|draft:)\s*", re.IGNORECASE)


def values(env: Mapping[str, str], changed: list[str]) -> dict[str, str]:
    """GitLab's variables as the environment the two checks read."""
    title = env.get("CI_MERGE_REQUEST_TITLE", "")
    labels = [label.strip() for label in env.get("CI_MERGE_REQUEST_LABELS", "").split(",") if label.strip()]
    return {
        "PR_TITLE": DRAFT.sub("", title),
        "PR_BODY": env.get("CI_MERGE_REQUEST_DESCRIPTION", ""),
        "PR_NUMBER": env.get("CI_MERGE_REQUEST_IID", "0"),
        "PR_NUMBER_MARK": "!",
        "PR_DRAFT": "true" if DRAFT.match(title) else "false",
        "PR_LABELS": json.dumps(labels),
        "CHANGED_FILES": "\n".join(changed),
        "BOARD_FILE": "docs/ledger/board.md",
        "BOARD_DIR": "docs/ledger/",
    }


def changed_files(base: str) -> list[str]:
    out = subprocess.run(["git", "diff", "--name-only", f"{base}...HEAD"], capture_output=True, text=True, check=True)
    return out.stdout.splitlines()


def refusal(env: Mapping[str, str]) -> str | None:
    """What GitLab refuses and GitHub does not need to."""
    if DRAFT.match(env.get("CI_MERGE_REQUEST_TITLE", "")):
        return "this is a draft, so nothing was checked: mark it ready, then run the pipeline again"
    body = env.get("CI_MERGE_REQUEST_DESCRIPTION", "")
    start = body.find(pr_ready_check.SUMMARY_START)
    if start >= 0 and body.find(pr_ready_check.SUMMARY_END, start) < 0:
        return (
            f"the check summary has no '{pr_ready_check.SUMMARY_END}' line, so part of it may be missing: paste the whole"
            " block at the top of the description, then run the pipeline again"
        )
    return None


def main() -> int:
    reason = refusal(os.environ)
    if reason:
        print(reason)
        return 1
    os.environ.update(values(os.environ, changed_files(os.environ["CI_MERGE_REQUEST_DIFF_BASE_SHA"])))
    failed = pr_ready_check.main() | kit_sync_check.main()
    if failed:
        if os.environ.get("CI_MERGE_REQUEST_DESCRIPTION_IS_TRUNCATED") == "true":
            print("The description was cut short: put the check summary at the top of it.")
        print("After editing the description or the labels, run this pipeline again.")
    return failed


if __name__ == "__main__":
    sys.exit(main())
