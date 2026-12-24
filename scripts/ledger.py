#!/usr/bin/env python3
"""The team ledger (`docs/ledger/`, X-60): read and write it cheaply, the same way with any assistant or by hand.

    python3 scripts/ledger.py status [--role SDE3] [--area web]
                                                         active board rows (not done or dropped), highest
                                                         priority first (P0, P1, P2), next free numbers and the
                                                         newest Progress log entries; --area keeps the rows of
                                                         one module (core, api, worker, web, docs; Q12)
    python3 scripts/ledger.py find X-58                  one item's row, on the board or in the archive
    python3 scripts/ledger.py log --role Lead --item X-60 --title "ledger split" [--text "- ..."]
                                                         a new Progress log entry (one file, never an edit of
                                                         another entry); prints its path
    python3 scripts/ledger.py plan-check docs/spec-x.md  a plan and the board fit together (X-101): every work item
                                                         has a row with the same owner and prerequisites, a
                                                         complete section and its own numbers; then what each role
                                                         is offered, in order
    python3 scripts/ledger.py archive [--keep 10]        done and dropped rows beyond the newest ten move from
                                                         the board to `archive/board-<YYYY-MM>.md`

Layout (`docs/ledger/README.md` explains the rules): `board.md` (Work board, one table; `pr-ready` reads it),
`state.md` (where things stand, open actions, standing facts), `roadmap.md` (later work), `log/` (one file per
Progress log entry, `YYYY-MM-DD-NN-<role>-<item>.md`, NN counting up within the day), `archive/` (older rows).
Standard library only; it never commits or pushes.
"""

from __future__ import annotations

import argparse
import re
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LEDGER = ROOT / "docs" / "ledger"
BOARD = LEDGER / "board.md"
LOG = LEDGER / "log"
ARCHIVE = LEDGER / "archive"
ROLES = ("Lead", "TL", "SDE3", "DevOpsTL", "DevOps", "FSDTL", "FSD")
CLOSED = ("done", "dropped")
NEXT_FREE = re.compile(r"^\*\*Next free:\*\*.*$", re.M)
ENTRY = re.compile(r"^(?P<day>\d{4}-\d{2}-\d{2})-(?P<seq>\d{2})-.+\.md$")
PRIORITY = 7  # X-61; older archived rows have none
AREA = 8  # the last column (Q12): core, api, worker, web, docs; a row
AREAS = ("core", "api", "worker", "web", "docs")  # may name several ("api, worker"); older rows have none


class LedgerError(Exception):
    """The ledger is not where or how this script expects it; the message says what to fix."""


def cells(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def is_row(line: str) -> bool:
    """A board row: a table line whose first cell is an item, not the header or the divider."""
    if not line.startswith("|") or line.startswith("|---") or line.startswith("| Item "):
        return False
    return bool(cells(line)) and bool(re.match(r"^[A-Z][A-Za-z]*-?\d", cells(line)[0]))


def closed(row: list[str]) -> bool:
    return len(row) > 3 and row[3].startswith(CLOSED)


def priority(row: list[str]) -> int:
    """P0 → 0, P1 → 1, P2 → 2; a row without a priority comes after them."""
    value = row[PRIORITY] if len(row) > PRIORITY else ""
    return int(value[1]) if re.fullmatch(r"P\d", value) else 9


def board_lines() -> list[str]:
    if not BOARD.exists():
        raise LedgerError(f"{BOARD.relative_to(ROOT)} is missing: pull dev")
    return BOARD.read_text(encoding="utf-8").splitlines()


def entries() -> list[Path]:
    """Progress log entries, oldest first (by date, then by NN within the day)."""
    return sorted((p for p in LOG.glob("*.md") if ENTRY.match(p.name)), key=lambda p: p.name)


def slug(text: str, limit: int = 48) -> str:
    words = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return words[:limit].rstrip("-") or "entry"


# ------------------------------------------------------------------ plan-check (X-101)
ITEM = re.compile(r"\b[A-Z][A-Za-z]*-?\d+[a-z]?\b")
NOT_ITEMS = re.compile(r"\b(?:ADR-\d+|P[0-2]|[A-Z]+-D\d+)\b")  # decisions and priorities look like items
CLAIM = re.compile(r"\b(?:(?P<adr>ADR-\d{3})|[Rr]evisions?\s+(?P<rev>\d{4}))\b")
SECTION_PARTS = ("**Builds:**", "**Tests:**", "**Done when:**")
PARTLY = re.compile(r"can start before|partly|(?<!^)\bafter\s+[A-Z][A-Za-z]*-?\d")


def names(text: str) -> list[str]:
    """The items a text names, in order; what stands in brackets is a remark."""
    plain = NOT_ITEMS.sub("", re.sub(r"\([^)]*\)", "", text))
    return list(dict.fromkeys(ITEM.findall(plain)))


def prerequisites(notes: str) -> list[str]:
    """The items of the notes' `after ...` parts: /next-item starts a row only when all of them are done."""
    return [i for part in notes.split(";") if part.strip().lower().startswith("after ") for i in names(part)]


def work_items(spec: str) -> dict[str, dict[str, str]]:
    """The spec's *Work items* table: item -> its cells by column name."""
    header: list[str] = []
    found: dict[str, dict[str, str]] = {}
    for line in spec.splitlines():
        if not line.startswith("|"):
            header = []
        elif {"#", "Owner", "After"} <= set(cells(line)):
            header = cells(line)
        elif header and is_row(line):
            found[cells(line)[0]] = dict(zip(header, cells(line), strict=False))
    return found


def all_rows() -> dict[str, list[str]]:
    """Every row, archived ones too; the board wins."""
    rows: dict[str, list[str]] = {}
    for source in [*sorted(ARCHIVE.glob("board-*.md")), BOARD]:
        if source.exists():
            rows |= {cells(x)[0]: cells(x) for x in source.read_text(encoding="utf-8").splitlines() if is_row(x)}
    return rows


def section(spec: str, item: str) -> str | None:
    found = re.search(rf"^### {re.escape(item)}\b.*?(?=^#{{1,3}} |\Z)", spec, re.M | re.S)
    return found.group(0) if found else None


def circle(after: dict[str, set[str]]) -> list[str]:
    """Items that wait for each other (or for such items); empty when the plan can be worked off."""
    left = dict(after)
    while ready := [i for i, need in left.items() if not need & left.keys()]:
        for item in ready:
            del left[item]
    return list(left)


def turns(items: list[str], rows: dict[str, list[str]], after: dict[str, set[str]]) -> list[str]:
    """What /next-item offers each role, turn by turn, if everyone finishes one item per turn."""
    left = sorted((i for i in items if not closed(rows[i])), key=lambda i: priority(rows[i]))
    left = [i for i in left if not rows[i][3].startswith("blocked")]
    held = [i for i in items if rows[i][3].startswith("blocked")]
    owners = list(dict.fromkeys(rows[i][2] for i in left))
    out, turn = [], 0
    while left:
        ready = [i for i in left if not after[i] & (set(left) | set(held))]
        taken = {o: next((i for i in ready if rows[i][2] == o), None) for o in owners}
        if not any(taken.values()):
            out.append(f"  never offered, waits for a blocked item or a circle: {', '.join(left)}")
            break
        turn += 1
        shown = []
        for owner, item in taken.items():
            if item is None:
                if any(rows[i][2] == owner for i in left):
                    shown.append(f"{owner} nothing ready")
                continue
            outside = [f"{p} ({rows[p][2]})" for p in sorted(after[item]) if p not in items]
            shown.append(f"{owner} {item}" + (f" [needs {', '.join(outside)}]" if outside else ""))
        out.append(f"  {turn}. " + "; ".join(shown))
        left = [i for i in left if i not in taken.values()]
    return out + [f"  blocked: {i} ({rows[i][3].removeprefix('blocked:').strip()})" for i in held]


def plan_check(path: Path) -> tuple[list[str], list[str]]:
    """What does not fit between a spec and the board, and the order in which its items are offered."""
    if not path.exists():
        raise LedgerError(f"{path} does not exist")
    spec, name = path.read_text(encoding="utf-8"), f"docs/{path.name}"
    planned, rows = work_items(spec), all_rows()
    if not planned:
        raise LedgerError(f"{name} has no table of work items with the columns #, Owner and After (spec-template.md)")
    found: list[str] = []
    after: dict[str, set[str]] = {}
    for item, row in rows.items():
        if len(row) > 6 and name in row[6] and item not in planned and not closed(row):
            found.append(f"{item}: its row points to {name}, which does not list it")
    for plan in sorted(set(re.findall(r"docs/plan-[\w-]+\.md", spec))):
        if not (ROOT / plan).exists():
            found.append(f"{plan} is named in the spec and does not exist")
    claims: dict[str, set[str]] = {}
    for item, row in rows.items():
        if not closed(row) and len(row) > 6:
            for claim in CLAIM.finditer(row[6]):
                claims.setdefault(claim.group("adr") or f"revision {claim.group('rev')}", set()).add(item)
    decisions = ROOT / "docs" / "decisions.md"
    recorded = set(re.findall(r"ADR-\d{3}", decisions.read_text(encoding="utf-8"))) if decisions.exists() else set()
    board = BOARD.read_text(encoding="utf-8")
    line = NEXT_FREE.search(board)
    free: dict[str, int] = {}
    for claim in CLAIM.finditer(line.group(0) if line else ""):
        kind, number = ("ADR", claim.group("adr")[4:]) if claim.group("adr") else ("revision", claim.group("rev"))
        free[kind] = int(number)
    for item, cols in planned.items():
        row = rows.get(item)
        if row is None:
            found.append(f"{item}: no row on the board")
            continue
        notes = row[6] if len(row) > 6 else ""
        need, noted = set(names(cols["After"])), set(prerequisites(notes))
        for other in sorted((need | noted) - rows.keys()):
            found.append(f"{item}: waits for {other}, which has no row on the board or in the archive")
        after[item] = {i for i in need | noted if i in rows and not closed(rows[i])}
        if closed(row):
            continue
        if name not in notes:
            found.append(f"{item}: its Notes do not name {name}, so /next-item does not lead to it")
        if cols["Owner"] != row[2] and not (row[2] in ("–", "") and cols["Owner"] not in ROLES):
            found.append(f"{item}: owner {cols['Owner']} in the spec, {row[2]} on the board")
        for i in sorted((need - noted) & after[item]):
            found.append(f"{item}: the spec says after {i}, the board's Notes do not")
        for i in sorted((noted - need) & after[item]):
            found.append(f"{item}: the board's Notes say after {i}, the spec does not")
        for part in [*notes.split(";"), *cols["After"].split(";")]:
            if PARTLY.search(re.sub(r"\([^)]*\)", "", part).strip()):
                found.append(f"{item}: '{part.strip()}' is a partial prerequisite: split that part off as its own item")
        text = section(spec, item)
        if text is None:
            found.append(f"{item}: no section '### {item}: ...' in the spec")
        elif not row[3].startswith("blocked"):
            missing = [p.strip("*:") for p in SECTION_PARTS if p not in text]
            if missing:
                found.append(f"{item}: its section has no {', '.join(missing)}")
        for claim in CLAIM.finditer(notes):
            number = claim.group("adr") or claim.group("rev")
            if claim.group("adr") in recorded:
                continue  # a reference to a recorded decision, not a claim
            shown = claim.group("adr") or f"revision {number}"
            if others := sorted(claims[shown] - {item}):
                found.append(f"{item}: {shown} is also claimed by {', '.join(others)}")
            if text and number not in text:
                found.append(f"{item}: {shown} is not named in its section of the spec")
            kind = "ADR" if claim.group("adr") else "revision"
            if kind in free and free[kind] <= int(number.removeprefix("ADR-")):
                found.append(f"{item}: {shown} is claimed, but *Next free* still says {free[kind]}")
    if stuck := circle({i: need & after.keys() for i, need in after.items()}):
        found.append(f"these items wait for each other: {', '.join(stuck)}")
    order = [i for i in rows if i in after]  # board order, as /next-item reads it
    return list(dict.fromkeys(found)), turns(order, rows, after)


# ------------------------------------------------------------------ commands
def areas(row: list[str]) -> set[str]:
    """The modules a row touches (the *Area* column); empty for rows from before Q12."""
    value = row[AREA] if len(row) > AREA else ""
    return {a.strip() for a in value.split(",") if a.strip() in AREAS}


def status(role: str | None, newest: int = 3, area: str | None = None) -> str:
    text = BOARD.read_text(encoding="utf-8") if BOARD.exists() else ""
    lines = board_lines()
    rows = [line for line in lines if is_row(line) and not closed(cells(line))]
    if role:
        rows = [line for line in rows if role in re.findall(r"\w+", cells(line)[2])]  # whole names: TL is not DevOpsTL
    if area:
        rows = [line for line in rows if area in areas(cells(line))]
    rows = sorted(rows, key=lambda line: priority(cells(line)))  # stable: board order within a priority
    found = NEXT_FREE.search(text)
    out = [
        found.group(0) if found else "(no 'Next free' line on the board)",
        "",
        f"Active rows{f' for {role}' if role else ''}{f' in area {area}' if area else ''} ({len(rows)}):",
    ]
    out += [line for line in lines if line.startswith("| Item ") or line.startswith("|---")][:2] + rows
    out += ["", f"Newest Progress log entries (read them before starting; {len(entries())} in all):"]
    for path in reversed(entries()[-newest:]):
        first = path.read_text(encoding="utf-8").splitlines()[0].lstrip("# ").strip()
        out.append(f"- {path.relative_to(ROOT)}: {first}")
    return "\n".join(out)


def find(item: str) -> str:
    sources = [BOARD, *sorted(ARCHIVE.glob("board-*.md"), reverse=True)]
    for source in sources:
        if not source.exists():
            continue
        for line in source.read_text(encoding="utf-8").splitlines():
            if is_row(line) and cells(line)[0] == item:
                return f"{source.relative_to(ROOT)}: {line}"
    raise LedgerError(f"item {item} is on neither the board nor the archive")


def new_entry(role: str, item: str, title: str, text: str | None, today: date | None = None) -> Path:
    if role not in ROLES:
        raise LedgerError(f"role must be one of {', '.join(ROLES)} (owners are roles, never names)")
    day = (today or date.today()).isoformat()
    seq = 1 + max((int(m.group("seq")) for p in LOG.glob(f"{day}-*.md") if (m := ENTRY.match(p.name))), default=0)
    LOG.mkdir(parents=True, exist_ok=True)
    path = LOG / f"{day}-{seq:02d}-{slug(role)}-{slug(item)}.md"
    body = text.strip() if text else "- **Built / decided:** \n- **Tested:** \n- **Not tested:** "
    path.write_text(f"# {day} ({role}: {item} {title})\n\n{body}\n", encoding="utf-8")
    return path


def archive(keep: int = 10) -> int:
    lines = board_lines()
    done = [i for i, line in enumerate(lines) if is_row(line) and closed(cells(line))]
    by_date = sorted(done, key=lambda i: (cells(lines[i])[5] if len(cells(lines[i])) > 5 else "", i))
    moving = set(by_date[: max(0, len(by_date) - keep)])
    if not moving:
        return 0
    ARCHIVE.mkdir(parents=True, exist_ok=True)
    head = next(
        (line for line in lines if line.startswith("| Item ")),
        "| Item | What | Owner | Status | Branch | Updated | Notes |",
    )
    divider = "|" + "---|" * len(cells(head))
    for i in sorted(moving):
        row = cells(lines[i])
        month = (row[5] if len(row) > 5 and re.match(r"\d{4}-\d{2}", row[5]) else date.today().isoformat())[:7]
        target = ARCHIVE / f"board-{month}.md"
        if not target.exists():
            target.write_text(
                f"# Work board archive, {month}\n\nDone and dropped rows moved off the board "
                "(`scripts/ledger.py archive`). Same columns as the board.\n\n"
                f"{head}\n{divider}\n",
                encoding="utf-8",
            )
        width = len(
            cells(next(line for line in target.read_text(encoding="utf-8").splitlines() if line.startswith("| Item ")))
        )
        with target.open("a", encoding="utf-8") as fh:  # an older archive has no Priority column
            fh.write("| " + " | ".join(row[:width]) + " |\n")
    BOARD.write_text("\n".join(line for i, line in enumerate(lines) if i not in moving) + "\n", encoding="utf-8")
    return len(moving)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    st = sub.add_parser("status", help="active rows, next free numbers, newest log entries")
    st.add_argument("--role", choices=ROLES)
    st.add_argument("--newest", type=int, default=3)
    st.add_argument("--area", choices=AREAS, help="only rows whose Area names this module")
    fd = sub.add_parser("find", help="one item's row, on the board or in the archive")
    fd.add_argument("item")
    lg = sub.add_parser("log", help="write a new Progress log entry")
    lg.add_argument("--role", required=True, choices=ROLES)
    lg.add_argument("--item", required=True)
    lg.add_argument("--title", required=True)
    lg.add_argument("--text", help="the entry's bullets; without it a template to fill in")
    pc = sub.add_parser("plan-check", help="a spec's work items and the board fit together")
    pc.add_argument("spec", type=Path)
    ar = sub.add_parser("archive", help="move older done and dropped rows off the board")
    ar.add_argument("--keep", type=int, default=10)
    args = parser.parse_args(argv)
    try:
        if args.command == "status":
            print(status(args.role, args.newest, args.area))
        elif args.command == "find":
            print(find(args.item))
        elif args.command == "log":
            print(new_entry(args.role, args.item, args.title, args.text).relative_to(ROOT))
        elif args.command == "plan-check":
            found, order = plan_check(args.spec)
            print("\n".join([f"- {f}" for f in found] or ["Spec and board fit together."]))
            print("\nOffered by /next-item, in turn (if each takes one turn):")
            print("\n".join(order))
            return 1 if found else 0
        else:
            print(f"{archive(args.keep)} rows moved to {ARCHIVE.relative_to(ROOT)}/")
    except LedgerError as exc:
        print(f"ledger: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
