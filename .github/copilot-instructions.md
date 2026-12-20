# Instructions for GitHub Copilot in this repository

The team works with Claude Code and GitHub Copilot side by side; both follow the same rules.

1. **Rules:** `CLAUDE.md` is this project's engineering guide and team workflow; follow it as written (the file
   name is historical: it applies to every assistant). Read *Scope and safety*, *Engineering rules* and
   *Team workflow* before changing anything.
2. **Your role:** the developer's role (`Lead`, `TL` or `SDE3`) is the line `My role: <role>` in their git-ignored
   `CLAUDE.local.md`; ask once if it is missing. Act only on Work board rows in that role's name. Owners are roles:
   never write a person's name, e-mail, workspace host or ID into the repository, a commit or a pull request.
3. **The ledger:** follow `docs/ledger/README.md`. At the start: `git switch dev && git pull`,
   `python3 scripts/setup_local.py`, `python3 scripts/ledger.py status --role <role>`, then read the newest log
   entries it names and `docs/ledger/state.md`. Do not read `docs/ledger/archive/` or old log entries unless you
   need something from them. Write a Progress log entry with `python3 scripts/ledger.py log ...` (a new file).
4. **Step by step:** the procedures in `.claude/skills/<name>/SKILL.md` are plain Markdown and apply to you too:
   `next-item` (pick up an item), `build-item` (with `checklist.md`), `ready-for-review`, `review-pr`, `after-merge`.
   When the developer asks for one of these, read that file and follow its steps.
5. **Before a pull request is marked ready:** `python3 scripts/check_before_pr.py` must print all ✅; paste its
   summary into *How it was tested* (the `pr-ready` check fails without it).
6. **Never:** merge, push to `dev` or `main`, start anything on the Databricks workspace without the Lead's OK, or
   commit secrets, client data or `CLAUDE.local.md`.
