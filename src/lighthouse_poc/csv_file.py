"""Safe reading and writing of the CSV files people upload and download (item MM13, ``docs/spec-model-management.md``).

``read_csv`` turns uploaded bytes into numbered rows, or refuses the whole file: too large, not UTF-8 (a byte-order mark
is accepted), not text, not well-formed, a header that does not name exactly the expected columns, no rows, too many
rows, a row with the wrong number of cells, or a cell a spreadsheet would run as a formula. The caller gives the columns,
the limits and the word for a row (``CsvSpec``) and keeps what the cells mean. ``write_csv`` writes a template or a
result file whose text cells are safe to open in a spreadsheet. Nothing is kept on disk; the messages never quote
file content.
"""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from typing import Iterable, Sequence

from .exceptions import LighthouseError

FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


class CsvFileInvalid(LighthouseError):
    """The whole file is refused; nothing was read further. ``reason`` is a short log-safe label, never file content."""

    def __init__(self, message: str, reason: str):
        super().__init__(message)
        self.reason = reason


@dataclass(frozen=True)
class CsvSpec:
    """What a file must look like: its columns (in any order), its limits, and the word for its rows in messages."""

    columns: tuple[str, ...]
    max_bytes: int
    max_rows: int
    rows_word: str = "rows"  # "The file has no people in it."


@dataclass(frozen=True)
class CsvRow:
    number: int  # the row's line in the file, the header being 1
    cells: dict[str, str]  # by column name, as written in the file (not stripped)


def read_csv(data: bytes, spec: CsvSpec) -> list[CsvRow]:
    """The rows of an uploaded file, blank rows left out, or ``CsvFileInvalid`` for the whole file."""
    if len(data) > spec.max_bytes:
        raise CsvFileInvalid(f"The file is larger than {spec.max_bytes // 1024} KB.", "too_large")
    try:
        text = data.decode("utf-8-sig")  # a byte order mark is accepted
    except UnicodeDecodeError:
        raise CsvFileInvalid("The file is not UTF-8 text. Save it as CSV UTF-8.", "not_utf8") from None
    if "\x00" in text:
        raise CsvFileInvalid("The file is not a CSV text file.", "binary")
    try:
        lines = list(csv.reader(io.StringIO(text, newline=""), strict=True))
    except csv.Error:
        raise CsvFileInvalid("The file is not a well-formed CSV file.", "malformed") from None
    if not lines:
        raise CsvFileInvalid("The file is empty.", "empty")
    header = [c.strip().lower() for c in lines[0]]
    if sorted(header) != sorted(spec.columns):
        raise CsvFileInvalid(
            f"The first row must name the columns {', '.join(spec.columns)}, as in the template.", "header"
        )
    at = {name: header.index(name) for name in spec.columns}
    body = [(n, row) for n, row in enumerate(lines[1:], start=2) if any(c.strip() for c in row)]
    if not body:
        raise CsvFileInvalid(f"The file has no {spec.rows_word} in it.", "no_rows")
    if len(body) > spec.max_rows:
        raise CsvFileInvalid(
            f"The file has more than {spec.max_rows} {spec.rows_word}. Split it into smaller files.", "too_many_rows"
        )
    rows: list[CsvRow] = []
    for number, row in body:
        if len(row) != len(spec.columns):
            raise CsvFileInvalid(f"Row {number} does not have {len(spec.columns)} columns.", "columns")
        if any(cell.startswith(FORMULA_START) for cell in row):
            raise CsvFileInvalid(
                f"Row {number} has a cell that starts with = + - @ or a tab, which a spreadsheet would run as a formula.",
                "formula",
            )
        rows.append(CsvRow(number, {name: row[i] for name, i in at.items()}))
    return rows


def safe_cell(value: str) -> str:
    """A cell as written back by the platform: a leading ``= + - @``, tab or carriage return would be run as a formula
    by a spreadsheet, so a ``'`` goes in front of it."""
    return "'" + value if value.startswith(FORMULA_START) else value


def write_csv(header: Sequence[str], rows: Iterable[Sequence[object]]) -> str:
    """A CSV file (``\\r\\n`` line ends, as spreadsheets write them) whose text cells are made safe with ``safe_cell``."""
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(header)
    for row in rows:
        writer.writerow([safe_cell(c) if isinstance(c, str) else c for c in row])
    return out.getvalue()
