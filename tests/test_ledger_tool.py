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
