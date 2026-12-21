"""scripts/pr_ready_check.py: GitHub check `pr-ready`."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "pr_ready_check.py"
LEDGER = (
    "| Item | What | Owner | Status | Branch | Updated | Notes |\n|---|---|---|---|---|---|---|\n"
    "| UM2 | People | @dev-one | done #152 | `feat/um2-people` | 2026-12-18 | Revision 0035 |\n"
    "| UM3 | CSV | @dev-two | in review #153 | `feat/um3-csv` | 2026-12-18 | after UM2 |\n"
)
GOOD = (
    "## How it was tested\nChecked with `python3 scripts/check_before_pr.py` on `feat/um2-people` at abc1234:\n"
    "- ✅ Branch: ok\n- ✅ ruff: no findings\n- ✅ pytest (Postgres included): 1702 passed\n"
    "- Not run: Databricks (local stack only)\n"
)


def _module():
    spec = importlib.util.spec_from_file_location("pr_ready_check", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _check(title="UM2: people", body=GOOD, number=152, draft=False, labels=(), changed=("src/x.py",)):
    return _module().problems(title, body, number, draft, list(labels), LEDGER, list(changed), "docs/backlog.md")


def test_a_ready_pull_request_with_summary_and_done_row_passes():
    assert _check() == []


def test_missing_or_failing_summary_fails():
    assert "no summary" in _check(body="tested locally")[0]
    assert "❌" in _check(body=GOOD.replace("✅ ruff", "❌ ruff"))[0]


def test_board_row_must_be_done_with_this_number():
    assert "`in review #153`" in _check(title="UM3: csv", number=153)[0]
    assert "done #999" in _check(number=999)[0]
    assert "no row" in _check(title="UM9: nothing")[0]
    assert _check(title="UM3: csv", number=153, labels=["typo"]) == []


def test_drafts_reverts_and_board_only_pull_requests_pass():
    assert _check(body="", draft=True) == []
    assert _check(title='Revert "UM2: people"', body="") == []
    assert _check(title="Backlog: plan X-52", body="", changed=["docs/backlog.md"]) == []
    assert "also changes" in _check(title="Board: claim X-52", body="", changed=["docs/backlog.md", "src/a.py"])[0]


def test_board_only_pull_requests_may_change_the_board_folder():
    """With BOARD_DIR the board row and a new log entry go in one board-only pull request; code still fails."""
    module = _module()
    ok = module.problems(
        "Board: claim X-60",
        "",
        160,
        False,
        [],
        LEDGER,
        ["docs/team/board.md", "docs/team/log/2026-12-20-01-lead-x-60.md"],
        "docs/team/board.md",
        "docs/team/",
    )
    assert ok == []
    bad = module.problems(
        "Board: claim X-60",
        "",
        160,
        False,
        [],
        LEDGER,
        ["docs/team/board.md", "scripts/a.py"],
        "docs/team/board.md",
        "docs/team",
    )
    assert "files under docs/team/" in bad[0] and "scripts/a.py" in bad[0]
    assert "also changes" in _check(title="Board: claim", body="", changed=["docs/backlog.md", "docs/team/x.md"])[0]


def test_a_title_without_an_item_fails():
    assert "title" in _check(title="Pras")[0]


def test_the_workflow_passes_pull_request_text_as_env_only():
    workflow = (ROOT / ".github" / "workflows" / "pr-ready.yml").read_text()
    run = workflow.split("run: |", 1)[1]
    assert "${{" not in run and "PR_BODY: ${{ github.event.pull_request.body }}" in workflow
