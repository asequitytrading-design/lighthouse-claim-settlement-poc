"""scripts/ledger.py (X-60): the team ledger in docs/ledger/, read and written the same way with any assistant."""

from __future__ import annotations

import importlib.util
import sys
from datetime import date
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
HEAD = "| Item | What | Owner | Status | Branch | Updated | Notes | Priority |\n|---|---|---|---|---|---|---|---|\n"


def _tool(tmp_path, rows: list[str]):
    spec = importlib.util.spec_from_file_location("ledger_tool", ROOT / "scripts" / "ledger.py")
    tool = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = tool
    spec.loader.exec_module(tool)
    tool.ROOT, tool.LEDGER = tmp_path, tmp_path / "docs" / "ledger"
    tool.BOARD, tool.LOG, tool.ARCHIVE = tool.LEDGER / "board.md", tool.LEDGER / "log", tool.LEDGER / "archive"
    tool.LEDGER.mkdir(parents=True)
    tool.BOARD.write_text("# Work board\n\n**Next free:** ADR-046, revision 0036\n\n" + HEAD + "\n".join(rows) + "\n")
    return tool


def _row(item, owner, status, updated, prio="–"):
    return f"| {item} | thing {item} | {owner} | {status} | – | {updated} | | {prio} |"


def test_status_shows_active_rows_of_a_role_and_the_newest_entries(tmp_path):
    tool = _tool(
        tmp_path,
        [
            _row("X-1", "SDE3", "open", "2026-12-20"),
            _row("X-2", "TL", "claimed", "2026-12-20"),
            _row("X-3", "SDE3", "done #9", "2026-12-19"),
            _row("X-4", "SDE3", "dropped: old", "2026-12-19"),
        ],
    )
    for n in range(5):
        tool.new_entry("SDE3", f"UM{n}", "work", None, date(2026, 12, 20))
    out = tool.status("SDE3")
    assert "| X-1 " in out and "| X-2 " not in out and "| X-3 " not in out and "| X-4 " not in out
    assert "Next free:** ADR-046" in out and "2026-12-20-05-sde3-um4.md" in out and "2026-12-20-02" not in out


def test_status_lists_the_highest_priority_first_and_keeps_board_order_within_one(tmp_path):
    tool = _tool(
        tmp_path,
        [
            _row("US12", "TL", "open", "2026-12-20", "P2"),
            _row("X-17", "TL", "open", "2026-12-20", "P0"),
            _row("X-70", "TL", "open", "2026-12-20"),
            _row("X-18", "TL", "claimed", "2026-12-20", "P0"),
            _row("AG1", "TL", "open", "2026-12-20", "P1"),
        ],
    )
    out = tool.status("TL")
    order = [out.index(f"| {item} ") for item in ("X-17", "X-18", "AG1", "US12", "X-70")]
    assert order == sorted(order)


def test_an_older_archive_without_the_priority_column_takes_rows_in_its_own_width(tmp_path):
    tool = _tool(
        tmp_path, [_row("X-1", "Lead", "done #1", "2026-11-01"), _row("X-2", "Lead", "open", "2026-11-01", "P0")]
    )
    tool.ARCHIVE.mkdir(parents=True)
    (tool.ARCHIVE / "board-2026-11.md").write_text(
        "# old\n\n| Item | What | Owner | Status | Branch | Updated | Notes |\n|---|---|---|---|---|---|---|\n"
    )
    assert tool.archive(keep=0) == 1
    moved = [line for line in (tool.ARCHIVE / "board-2026-11.md").read_text().splitlines() if line.startswith("| X-1 ")]
    assert len(tool.cells(moved[0])) == 7


def test_log_entries_are_new_files_numbered_within_the_day(tmp_path):
    tool = _tool(tmp_path, [])
    first = tool.new_entry("Lead", "X-60", "ledger split", "- built", date(2026, 12, 20))
    second = tool.new_entry("TL", "UM3", "csv", None, date(2026, 12, 20))
    assert first.name == "2026-12-20-01-lead-x-60.md" and second.name == "2026-12-20-02-tl-um3.md"
    assert first.read_text().startswith("# 2026-12-20 (Lead: X-60 ledger split)\n\n- built")
    assert "**Tested:**" in second.read_text()
    with pytest.raises(tool.LedgerError):
        tool.new_entry("Someone", "X-1", "named person", None)  # owners are roles, never names


def test_archive_keeps_the_newest_closed_rows_and_find_still_finds_the_rest(tmp_path):
    rows = [_row(f"X-{n}", "Lead", "done #1", f"2026-11-{10 + n:02d}") for n in range(5)]
    tool = _tool(tmp_path, [*rows, _row("X-9", "SDE3", "open", "2026-11-01")])
    assert tool.archive(keep=2) == 3
    board = tool.BOARD.read_text()
    assert "X-9" in board and "X-3" in board and "X-4" in board and "| X-0 " not in board
    archived = (tool.ARCHIVE / "board-2026-11.md").read_text()
    assert "| X-0 " in archived and archived.count("| Item |") == 1
    assert tool.find("X-0").startswith("docs/ledger/archive/board-2026-11.md") and tool.find("X-9").startswith(
        "docs/ledger/board.md"
    )
    with pytest.raises(tool.LedgerError):
        tool.find("X-99")
    assert tool.archive(keep=2) == 0


def test_the_repository_ledger_reads():
    """The real board parses: every row has seven cells and the item column names an item."""
    tool_spec = importlib.util.spec_from_file_location("ledger_real", ROOT / "scripts" / "ledger.py")
    tool = importlib.util.module_from_spec(tool_spec)
    tool_spec.loader.exec_module(tool)
    rows = [line for line in tool.board_lines() if tool.is_row(line)]
    assert rows and all(len(tool.cells(line)) == 9 for line in rows)
    active = [tool.cells(line) for line in rows if not tool.closed(tool.cells(line))]
    assert all(tool.priority(row) < 9 for row in active)  # every open row has P0, P1 or P2
    assert all(tool.areas(row) for row in active)  # and names its module(s) (Q12)
    cells = [tool.cells(line) for line in rows]
    assert all(set(c.strip() for c in row[tool.AREA].split(",")) <= {*tool.AREAS, "–"} for row in cells)
    assert "Next free" in tool.status(None)


def test_status_filters_by_area_and_reads_rows_without_one(tmp_path):
    tool = _tool(
        tmp_path,
        [
            _row("Q3", "Lead", "open", "2026-12-21", "P0") + " worker |",
            _row("Q6", "Lead", "open", "2026-12-21", "P0") + " api, worker |",
            _row("Q5", "Lead", "open", "2026-12-21", "P0") + " web |",
            _row("X-9", "Lead", "open", "2026-12-21", "P1"),
        ],
    )  # from before the column
    out = tool.status("Lead", area="worker")
    assert "| Q3 " in out and "| Q6 " in out and "| Q5 " not in out and "| X-9 " not in out
    assert "in area worker (2)" in out
    assert "| X-9 " in tool.status("Lead") and tool.areas(tool.cells(_row("X-9", "Lead", "open", "x"))) == set()


# ------------------------------------------------------------------ plan-check (X-101)
SPEC = "docs/spec-thing.md"
PARTS = "**Builds:** revision 0036.\n\n**Tests:** x\n\n**Done when:** y\n"


def _planned(item, owner, notes, status="open", prio="P1"):
    return f"| {item} | thing | {owner} | {status} | – | 2026-12-23 | `{SPEC}`; {notes} | {prio} | core |"


def _spec(tool, rows, parts=PARTS):
    table = "| # | Item | Owner | Size | After |\n|---|---|---|---|---|\n"
    table += "".join(f"| {i} | thing | {owner} | S | {after} |\n" for i, owner, after in rows)
    path = tool.ROOT / SPEC
    path.write_text("# Spec\n\n" + table + "\n" + "".join(f"### {i}: thing\n\n{parts}\n" for i, _, _ in rows))
    return path


def test_plan_check_accepts_a_plan_that_fits_and_shows_the_order(tmp_path):
    tool = _tool(
        tmp_path,
        [
            _planned("ZZ0", "Lead", "docs only", "done #5"),
            _planned("ZZ1", "TL", "revision 0035"),
            _planned("ZZ2", "SDE3", "after ZZ1, X-9; built on the API in the spec"),
            _planned("ZZ3", "TL", "after ZZ2 (the page)"),
            _planned("ZZ4", "–", "after ZZ3", "blocked: an answer from outside"),
            _row("X-9", "Lead", "open", "2026-12-20", "P1"),
        ],
    )
    path = _spec(
        tool,
        [
            ("ZZ0", "Lead", "–"),
            ("ZZ1", "TL", "ZZ0"),
            ("ZZ2", "SDE3", "ZZ1, X-9 (small)"),
            ("ZZ3", "TL", "ZZ2"),
            ("ZZ4", "not assigned", "ZZ3"),
        ],
        PARTS.replace("0036", "0035"),
    )
    found, order = tool.plan_check(path)
    assert found == []
    assert order == [
        "  1. TL ZZ1; SDE3 nothing ready",
        "  2. TL nothing ready; SDE3 ZZ2 [needs X-9 (Lead)]",
        "  3. TL ZZ3",
        "  blocked: ZZ4 (an answer from outside)",
    ]


@pytest.mark.parametrize(
    ("spec_row", "board_row", "message"),
    [
        (("ZZ1", "TL", "–"), None, "ZZ1: no row on the board"),
        (("ZZ1", "TL", "–"), _planned("ZZ1", "SDE3", "x"), "owner TL in the spec, SDE3 on the board"),
        (("ZZ1", "TL", "X-9"), _planned("ZZ1", "TL", "x"), "the spec says after X-9"),
        (("ZZ1", "TL", "–"), _planned("ZZ1", "TL", "after X-9"), "Notes say after X-9, the spec does not"),
        (("ZZ1", "TL", "X-77"), _planned("ZZ1", "TL", "after X-77"), "X-77, which has no row"),
        (("ZZ1", "TL", "–"), _planned("ZZ1", "TL", "list first; scorecards after X-9"), "partial prerequisite"),
        (("ZZ1", "TL", "–"), _row("ZZ1", "TL", "open", "2026-12-20"), "do not name docs/spec-thing.md"),
        (("ZZ1", "TL", "–"), _planned("ZZ1", "TL", "revision 0034"), "also claimed by X-8"),
        (("ZZ1", "TL", "–"), _planned("ZZ1", "TL", "revision 0035"), "revision 0035 is not named in its section"),
        (("ZZ1", "TL", "–"), _planned("ZZ1", "TL", "revision 0036"), "*Next free* still says 36"),
        (("ZZ1", "TL", "–"), _planned("ZZ1", "TL", "ADR-046"), "ADR-046 is claimed, but *Next free* still says 46"),
    ],
)
def test_plan_check_names_what_does_not_fit(tmp_path, spec_row, board_row, message):
    others = [_row("X-9", "Lead", "open", "2026-12-20"), _planned("X-8", "TL", "revision 0034").replace(SPEC, "other")]
    tool = _tool(tmp_path, [r for r in [board_row, *others] if r])
    found, _ = tool.plan_check(_spec(tool, [spec_row]))
    assert any(message in f for f in found), found


def test_plan_check_finds_circles_missing_sections_and_rows_the_spec_forgot(tmp_path):
    tool = _tool(
        tmp_path, [_planned("ZZ1", "TL", "after ZZ2"), _planned("ZZ2", "TL", "after ZZ1"), _planned("ZZ3", "TL", "x")]
    )
    found, order = tool.plan_check(_spec(tool, [("ZZ1", "TL", "ZZ2"), ("ZZ2", "TL", "ZZ1")], "**Builds:** x\n"))
    assert "these items wait for each other: ZZ1, ZZ2" in found and "never offered" in order[0]
    assert "ZZ1: its section has no Tests, Done when" in found
    assert "ZZ3: its row points to docs/spec-thing.md, which does not list it" in found


def test_plan_check_says_when_there_is_nothing_to_check(tmp_path):
    tool = _tool(tmp_path, [])
    (tool.ROOT / SPEC).write_text("# Spec without items\n")
    with pytest.raises(tool.LedgerError, match="no table of work items"):
        tool.plan_check(tool.ROOT / SPEC)
    with pytest.raises(tool.LedgerError, match="does not exist"):
        tool.plan_check(tool.ROOT / "docs/spec-none.md")


def test_a_role_lists_only_its_own_rows(tmp_path):
    owners = {"X-1": "TL", "X-2": "DevOpsTL", "X-3": "DevOps", "X-4": "Lead, DevOps", "X-5": "FSDTL", "X-6": "FSD"}
    tool = _tool(tmp_path, [_row(i, owner, "open", "2026-12-20") for i, owner in owners.items()])
    tool.new_entry("DevOpsTL", "X-2", "work", None, date(2026, 12, 20))
    shown = {
        role: [i for i in owners if f"| {i} |" in tool.status(role)]
        for role in ("TL", "DevOpsTL", "DevOps", "FSDTL", "FSD")
    }
    assert shown == {"TL": ["X-1"], "DevOpsTL": ["X-2"], "DevOps": ["X-3", "X-4"], "FSDTL": ["X-5"], "FSD": ["X-6"]}


def test_a_gitlab_number_counts_like_a_github_one(tmp_path):
    """GL-D4: `done !12` closes a row and `in review !13` does not (GitLab merge requests)."""
    tool = _tool(
        tmp_path,
        [_row("X-1", "Lead", "done !12", "2026-12-26"), _row("X-2", "Lead", "in review !13", "2026-12-26")],
    )
    out = tool.status("Lead")
    assert "X-2" in out and "| X-1 |" not in out
