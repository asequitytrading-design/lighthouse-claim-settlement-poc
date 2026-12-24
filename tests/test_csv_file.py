"""MM13: the shared safe reading and writing of CSV files (docs/spec-model-management.md), tested with made-up columns
that are not the people import's: a list of questions for a member-questions and an underwriting use case."""

import csv
import io

import pytest

from lighthouse_poc.csv_file import FORMULA_START, CsvFileInvalid, CsvRow, CsvSpec, read_csv, safe_cell, write_csv

SPEC = CsvSpec(("use_case", "question", "priority", "note"), max_bytes=2048, max_rows=3, rows_word="questions")
HEAD = "use_case,question,priority,note\r\n"


def _file(*rows: str, head: str = HEAD, prefix: bytes = b"") -> bytes:
    return prefix + (head + "".join(f"{r}\r\n" for r in rows)).encode()


def _refused(data: bytes, spec: CsvSpec = SPEC) -> CsvFileInvalid:
    with pytest.raises(CsvFileInvalid) as caught:
        read_csv(data, spec)
    return caught.value


def test_rows_are_numbered_by_their_line_and_cells_are_named_by_column():
    rows = read_csv(
        _file("member questions,When does cover start?,high, ", "underwriting,Is a medical exam needed?,low,"), SPEC
    )
    assert rows == [
        CsvRow(
            2, {"use_case": "member questions", "question": "When does cover start?", "priority": "high", "note": " "}
        ),
        CsvRow(3, {"use_case": "underwriting", "question": "Is a medical exam needed?", "priority": "low", "note": ""}),
    ]


def test_columns_may_come_in_any_order_and_any_case_and_blank_rows_are_left_out():
    head = " Note ,PRIORITY,question,use_case\r\n"
    rows = read_csv(_file("checked,high,Which documents are needed?,prior authorization", ",,,", "", head=head), SPEC)
    assert [r.number for r in rows] == [2]
    assert rows[0].cells == {
        "use_case": "prior authorization",
        "question": "Which documents are needed?",
        "priority": "high",
        "note": "checked",
    }


def test_a_byte_order_mark_from_a_spreadsheet_is_accepted():
    rows = read_csv(_file("policy service,Can I change my beneficiary?,low,", prefix=b"\xef\xbb\xbf"), SPEC)
    assert rows[0].cells["use_case"] == "policy service"


def test_quoted_cells_keep_their_commas_and_line_breaks():
    rows = read_csv(_file('member questions,"Is dental covered, and from when?",high,"two\nlines"'), SPEC)
    assert rows[0].cells["question"] == "Is dental covered, and from when?"
    assert rows[0].cells["note"] == "two\nlines"


@pytest.mark.parametrize(
    ("data", "reason", "message"),
    [
        (b"x" * 2049, "too_large", "The file is larger than 2 KB."),
        (_file("underwriting,caf\xe9,low,").replace(b"\xc3\xa9", b"\xe9"), "not_utf8", "Save it as CSV UTF-8."),
        (_file("underwriting,a\x00b,low,"), "binary", "not a CSV text file"),
        (_file('underwriting,"open,low,'), "malformed", "not a well-formed CSV file"),
        (b"", "empty", "The file is empty."),
        (_file(head="use_case,question,priority\r\n"), "header", "use_case, question, priority, note"),
        (_file(head="use_case,question,priority,note,extra\r\n"), "header", "as in the template"),
        (_file(), "no_rows", "The file has no questions in it."),
        (_file(*["underwriting,q,low,"] * 4), "too_many_rows", "more than 3 questions. Split it into smaller files."),
        (_file("underwriting,q,low"), "columns", "Row 2 does not have 4 columns."),
    ],
)
def test_the_whole_file_is_refused_with_a_reason_and_words_that_never_quote_it(data, reason, message):
    refused = _refused(data)
    assert refused.reason == reason
    assert message in str(refused)


@pytest.mark.parametrize("start", FORMULA_START)
def test_a_cell_a_spreadsheet_would_run_as_a_formula_refuses_the_file(start):
    refused = _refused(_file("underwriting,fine,low,", f'member questions,"{start}HYPERLINK(x)",low,'))
    assert refused.reason == "formula"
    assert str(refused).startswith("Row 3 has a cell that starts with")
    assert "HYPERLINK" not in str(refused)


def test_the_limits_are_the_callers():
    roomy = CsvSpec(SPEC.columns, max_bytes=64 * 1024, max_rows=10)
    assert len(read_csv(_file(*["underwriting,q,low,"] * 4), roomy)) == 4
    assert "more than 10 rows" in str(_refused(_file(*["underwriting,q,low,"] * 11), roomy))


def test_safe_cell_puts_a_quote_before_a_formula_start_only():
    assert [safe_cell(s + "x") for s in FORMULA_START] == ["'" + s + "x" for s in FORMULA_START]
    assert safe_cell("When does cover start?") == "When does cover start?"
    assert safe_cell("") == ""


def test_write_csv_makes_text_cells_safe_and_leaves_numbers_as_they_are():
    text = write_csv(("row", "question", "outcome"), [(2, "=1+1", "added"), (3, "Is dental covered, too?", "-")])
    assert text.endswith("\r\n") and "\r\n" in text
    assert list(csv.reader(io.StringIO(text))) == [
        ["row", "question", "outcome"],
        ["2", "'=1+1", "added"],
        ["3", "Is dental covered, too?", "'-"],
    ]


def test_a_written_template_reads_back_as_it_was_written():
    rows = [("member questions", "When does cover start?", "high", ""), ("underwriting", "Exam needed?", "low", "x")]
    back = read_csv(write_csv(SPEC.columns, rows).encode(), SPEC)
    assert [tuple(r.cells[c] for c in SPEC.columns) for r in back] == rows
