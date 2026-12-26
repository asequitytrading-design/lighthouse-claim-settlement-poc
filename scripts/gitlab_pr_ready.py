#!/usr/bin/env python3
"""The `pr-ready` job on GitLab (GL4): `pr_ready_check` and `kit_sync_check` with GitLab's merge request values.

A draft is told by the title (`Draft: ...`), labels are a comma list, the board row says `done !<n>` (GL-D4) and
GitLab cuts a long description short in its variable, so the check summary belongs at the top of it. Editing a
description starts no pipeline: run the job again. Never shipped.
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


def main() -> int:
    os.environ.update(values(os.environ, changed_files(os.environ["CI_MERGE_REQUEST_DIFF_BASE_SHA"])))
    failed = pr_ready_check.main() | kit_sync_check.main()
    if failed:
        if os.environ.get("CI_MERGE_REQUEST_DESCRIPTION_IS_TRUNCATED") == "true":
            print("The description was cut short: put the check summary at the top of it.")
        print("After editing the description or the labels, run this pipeline again.")
    return failed


if __name__ == "__main__":
    sys.exit(main())
