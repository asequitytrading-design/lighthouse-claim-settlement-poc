# The ledger: how to read and update it

The same steps for everyone: by hand, with Claude Code or with GitHub Copilot. The ledger is read from `dev`.
`python3 scripts/ledger.py` does the reading and writing below; it never commits or pushes.

| File | Holds | Read it |
|---|---|---|
| `board.md` | The Work board: one table, active rows and the ten newest closed ones, a *Priority* per row; *Next free* numbers | at the start of every session; `pr-ready` checks it |
| `state.md` | Where things stand, open actions outside the board, standing facts | at the start of every session |
| `roadmap.md` | Later work not yet on the board | when planning |
| `log/` | The Progress log: one file per entry, `YYYY-MM-DD-NN-<role>-<item>.md` | the newest three at the start |
| `archive/` | Closed board rows by month; the ledger before the split | only to look something up |

## At the start of a session

1. `git switch dev && git pull`, then `python3 scripts/setup_local.py`.
2. `python3 scripts/ledger.py status --role <Lead|TL|SDE3|DevOpsTL|DevOps|FSDTL|FSD>`: active rows, next free numbers and the newest log
   entries. Read those entries and `state.md`. Also `gh pr list --base dev`.
3. Work only on a row in your role's name. A prerequisite on another row: `python3 scripts/ledger.py find <item>`
   (it also looks in the archive).

Do not read the archive or old log entries unless you need something from them: they are history.

## While working

- **Your row only.** Change the board row of your item (status, branch, *Updated*, *Notes*); never another
  role's row. A shared number (ADR, revision, coupling map) is claimed in your row's *Notes* and the *Next free*
  line moves on.
- **Statuses:** `open`, `claimed`, `in review #<pr>`, `done #<pr>`, `blocked: <reason>`, `dropped: <reason>`.
  `#<n>` is a GitHub pull request, `!<n>` a GitLab merge request (GitLab counts from 1 again, so the two are
  different changes; old rows keep their `#`).
- **Priority** (set by the Lead): `P0` now, `P1` next, `P2` later; `–` on closed rows. Pick the
  highest ready priority first; `ledger.py status` lists rows in that order.
- **Area** (last column, Q12): the module(s) the item touches, `core`, `api`, `worker`, `web` or `docs`, a comma
  list when it spans several (`api, worker`). `python3 scripts/ledger.py status --area web` shows one module's rows;
  at the split each repository takes the rows of its module.
- **Progress log:** `python3 scripts/ledger.py log --role <role> --item <item> --title "<short title>"` writes a
  new file; fill in what was built or decided, how it was tested, what was not, and anything to do after pulling.
  Never edit someone else's entry; correct with a new one.
- **State:** change `state.md` only where your work changed the current state; keep it short.
- **Board-only pull requests** (`Board: ...`: claiming, handing over, planning, unplanned work as `X-<n>`) change
  files in `docs/ledger/` only.
- **Planning:** `/plan-work`. `python3 scripts/ledger.py plan-check docs/spec-<topic>.md` compares the spec's *Work items*
  with the board (rows, owners, prerequisites, shared numbers) and shows what each role is offered first.
- **Tidy:** when more than ten closed rows are on the board, `python3 scripts/ledger.py archive` in your next
  board-only pull request.
- **Merge conflicts:** in `board.md` keep both sides (all rows); log entries are separate files and do not conflict.
