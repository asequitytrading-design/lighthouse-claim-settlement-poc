#!/usr/bin/env python3
"""Keep the Copilot kit in step with our own team skills and rules (X-52; never shipped).

The client's repository gets its agent rules and skills from `handover/copilot/` (AGENTS.md, .github/skills,
.github/copilot-instructions.md, workflows, backlog). Our own are `CLAUDE.md` and `.claude/skills/`. A pull
request that changes ours must change the kit too, or carry the label `no-kit-change` (for a change that does not
apply to the client, e.g. a rule about our own hand-over). Run by the `pr-ready` workflow.

Reads CHANGED_FILES (one per line) and PR_LABELS (JSON list) from the environment.
"""

from __future__ import annotations

import json
import os
import sys

OURS = (
    "CLAUDE.md",
    ".claude/skills/",
    "scripts/check_before_pr.py",
    "scripts/pr_ready_check.py",
    ".github/pull_request_template.md",
    "docs/rules/",
    ".github/instructions/",
)  # Q12: the shared rules and the per-module Copilot instructions
KIT = "handover/copilot/"


def problem(changed: list[str], labels: list[str]) -> str | None:
    touched = sorted(f for f in changed if f == OURS[0] or any(f.startswith(p) or f == p for p in OURS[1:]))
    if not touched or "no-kit-change" in labels or any(f.startswith(KIT) for f in changed):
        return None
    return (
        "this pull request changes our agent rules or skills (" + ", ".join(touched[:4]) + ") but not the "
        "Copilot kit in handover/copilot/: make the same change there (AGENTS.md, .github/skills/...), or add "
        "the label `no-kit-change` when it does not apply to the client"
    )


def main() -> int:
    found = problem(
        [f for f in os.environ.get("CHANGED_FILES", "").splitlines() if f],
        json.loads(os.environ.get("PR_LABELS", "[]") or "[]"),
    )
    if found:
        print(f"::error::{found}")
        return 1
    print("Copilot kit: in step (or not affected).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
