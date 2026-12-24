# Project ledger

Moved to `docs/ledger/` on 2026-12-20 (X-60), so a session reads a few kilobytes instead of the whole history:

- `docs/ledger/README.md`: how to read and update it (the same for everyone, with any assistant)
- `docs/ledger/board.md`: the Work board
- `docs/ledger/state.md`: where things stand, open actions, standing facts
- `docs/ledger/roadmap.md`: later work
- `docs/ledger/log/`: the Progress log, one file per entry
- `docs/ledger/archive/`: closed board rows and the ledger before the split

Quick view: `python3 scripts/ledger.py status --role <Lead|TL|SDE3|DevOpsTL|DevOps|FSDTL|FSD>`.
