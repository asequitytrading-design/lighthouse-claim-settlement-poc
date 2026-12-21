"""scripts/check_before_pr.py: the parts that run without Git, Postgres or npm."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "check_before_pr.py"


def _module():
    spec = importlib.util.spec_from_file_location("check_before_pr", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses look the module up
    spec.loader.exec_module(module)
    return module


def test_ui_checks_run_only_when_ui_files_changed():
    m = _module()
    assert m.ui_changed(["apps/lighthouse_demo/web/src/components/ui.tsx", "docs/backlog.md"])
    assert not m.ui_changed(["src/lighthouse_poc/access/names.py", "apps/lighthouse_demo/README.md"])


def test_pytest_counts_read_the_closing_line():
    m = _module()
    assert (
        m.pytest_counts("....\nFAILED tests/x.py::t\n2 failed, 60 passed, 1 warning in 5.57s") == "2 failed, 60 passed"
    )
    assert m.pytest_counts("1695 passed, 1 skipped, 26 warnings in 58.33s") == "1695 passed, 1 skipped"
    assert m.pytest_counts("") == "no result"


def test_postgres_tests_are_part_of_the_run_and_an_unreachable_database_fails():
    m = _module()
    assert "5434/lighthouse" in m.DEFAULT_PG_URL
    result = m.check_pytest("postgresql+psycopg://u:p@127.0.0.1:1/lighthouse")  # nothing listens on port 1
    assert not result.ok and "LIGHTHOUSE_TEST_PG_URL" in result.detail


def test_summary_marks_every_check_and_says_databricks_was_not_run():
    m = _module()
    text = m.summary(
        [m.Result("ruff", True, "no findings"), m.Result("pytest (Postgres included)", False, "2 failed")],
        "abc1234",
        "feat/x-1",
    )
    assert "✅ ruff: no findings" in text and "❌ pytest (Postgres included): 2 failed" in text
    assert "Not run: Databricks" in text and "feat/x-1" in text


def test_the_base_branch_comes_from_the_environment_first(monkeypatch):
    monkeypatch.setenv("BASE_BRANCH", "main")
    assert _module().base_branch() == "main"


def test_without_postgres_the_summary_says_so_and_has_no_failure():
    m = _module()
    text = m.summary(
        [
            m.Result("pytest (without Postgres)", True, "10 passed"),
            m.Result("Postgres platform tests", True, "skipped here (--no-postgres)", skipped=True),
        ],
        "abc",
        "feat/x",
    )
    assert "⏭️ Postgres platform tests" in text and "❌" not in text
