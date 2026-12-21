---
name: ready-for-review
description: Make the current item's pull request ready for a teammate's review - merge dev, run scripts/check_before_pr.py until every check is green, fill the description from the template with the check summary, set the board row to done and add the Progress log entry, then mark it ready. Use when a developer says the item is built, asks to open or finish the pull request, or asks for a review.
---

# Ready for review

## Steps

1. **Role and item** as in `/build-item` (branch → item; row in the role's name). Stop on `dev` or `main`.
2. **Everything committed.** `git status`: commit what belongs to the item (`<item>: <what>`); never commit
   `CLAUDE.local.md`, `.env`, `config/environments/*.local.yaml` or `config/access/dev_names.local.yaml`. Run
   `python scripts/lh_env.py clean` if generated workspace files changed.
3. **Up to date with dev.** `git fetch origin && git merge origin/dev`. On a conflict in `docs/ledger/board.md` keep
   both sides (all rows); log entries are separate files. Other conflicts: resolve with the developer, never by dropping
   their teammates' changes. If `dev` brought a revision, renumber yours if the numbers collide (whoever merges
   second renumbers) and update the board *Notes*.
   If the item changed `CLAUDE.md`, `.claude/skills/`, `scripts/check_before_pr.py`, `scripts/pr_ready_check.py`
   or the pull request template, make the same change in the client's Copilot kit (`handover/copilot/`) now, or
   add the label `no-kit-change` when it does not apply to the client (`docs/rules/team-workflow.md`, *Copilot kit*).
4. **The checks.** `python3 scripts/check_before_pr.py`. Fix every ❌ and run it again until it prints
   *Ready for review.* Never skip a failing test, mark it skipped or weaken it to get green; if a failure is not
   caused by this change, show it to the developer and stop.
5. **Board and log** (in this branch):
   - The item's row: *Status* `done #<pr>`, *Updated* today, *Notes* keep the reserved numbers.
   - Progress log: `python3 scripts/ledger.py log --role <role> --item <item> --title "<short title>"` writes a
     new file in `docs/ledger/log/`; fill in what was built, what was tested and what was not, and **After pulling:** steps (e.g. `python3 scripts/setup_local.py`
     applies revision 00NN; restart the app).
   - The spec's status marker for the item.
   Commit `Board: <item> done #<pr>` and push.
6. **Description.** Rewrite the pull request body from `.github/pull_request_template.md`:
   - *What changed*: short, by area (data, API, UI, docs).
   - *How it was tested*: paste the summary block printed by `check_before_pr.py` (from `Checked with` to
     `Not run:`), plus anything checked by hand (browser at 1440 px, keyboard) and what was not tested.
   - The rules checklist outcome from `/build-item` (done / does not apply).
   - Tick the template's checklist truthfully.
   `gh pr edit <n> --body-file <file>`.
7. **Ready.** `gh pr ready <n>`. Wait for CI (`gh pr checks <n> --watch`); both `test` and `pr-ready` must pass.
8. **Ask for a review.** Tell the developer to ask a teammate to run `/review-pr <n>`. Merging is the Lead's,
   after the teammate's review has no open findings: never merge it yourself, never use `--admin`.

## Never

- Mark ready with a red check, a missing summary, or a board row that is not `done #<pr>`.
- Force-push, reset or rewrite history on a shared branch.
