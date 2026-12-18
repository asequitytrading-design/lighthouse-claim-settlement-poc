"""scripts/pr_ready_check.py (X-51): GitHub check `pr-ready`, and the team skills in .claude/skills."""
from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "pr_ready_check.py"
LEDGER = ("| Item | What | Owner | Status | Branch | Updated | Notes |\n|---|---|---|---|---|---|---|\n"
          "| UM2 | People | SDE3 | done #152 | `feat/um2-people` | 2026-12-18 | Revision 0035 |\n"
          "| UM3 | CSV | TL | in review #153 | `feat/um3-csv` | 2026-12-18 | after UM2 |\n")
GOOD = ("## How it was tested\nChecked with `python3 scripts/check_before_pr.py` on `feat/um2-people` at abc1234:\n"
        "- ✅ Branch: ok\n- ✅ ruff: no findings\n- ✅ pytest (Postgres included): 1702 passed\n"
        "- Not run: Databricks (local stack only)\n")


def _module():
    spec = importlib.util.spec_from_file_location("pr_ready_check", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _check(title="UM2: people", body=GOOD, number=152, draft=False, labels=(), changed=("src/x.py",)):
    return _module().problems(title, body, number, draft, list(labels), LEDGER, list(changed))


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
    assert _check(title="Board: claim X-52", body="", changed=["docs/ledger.md"]) == []
    assert "also changes" in _check(title="Board: claim X-52", body="", changed=["docs/ledger.md", "src/a.py"])[0]


def test_a_title_without_an_item_fails():
    assert "title" in _check(title="Pras")[0]


def test_the_workflow_passes_pull_request_text_as_env_only():
    workflow = (ROOT / ".github" / "workflows" / "pr-ready.yml").read_text()
    run = workflow.split("run: |", 1)[1]
    assert "github.event" not in run and "PR_BODY: ${{ github.event.pull_request.body }}" in workflow


def test_every_team_skill_has_a_name_and_description_and_names_no_person():
    skills = sorted((ROOT / ".claude" / "skills").glob("*/SKILL.md"))
    assert {p.parent.name for p in skills} == {"next-item", "build-item", "ready-for-review", "review-pr", "after-merge"}
    for path in [*skills, *(ROOT / ".claude" / "skills").glob("*.md"), ROOT / ".claude" / "skills" / "build-item" / "checklist.md"]:
        text = path.read_text()
        if path.name == "SKILL.md":
            head = text.split("---")[1]
            assert re.search(rf"^name: {path.parent.name}$", head, re.M) and re.search(r"^description: .{40,}", head, re.M)
        assert not re.search(r"[\w.+-]+@[\w-]+\.[a-z]{2,}", text), path              # no e-mail addresses
        assert "cloud.databricks.com" not in text and "My role: <Lead|TL|SDE3>" in (ROOT / ".claude/skills/role.md").read_text()
