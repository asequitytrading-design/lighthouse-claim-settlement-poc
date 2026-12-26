---
name: ready-for-review
description: Make the current item's pull request ready for a teammate's review - merge dev, run scripts/check_before_pr.py until every check is green, fill the description from the template with the check summary, set the board row to done and add the Progress log entry, then mark it ready. Use when a developer says the item is built, asks to open or finish the pull request, or asks for a review.
---

# Ready for review

The operations in **bold** are commands of GitHub or GitLab: `.claude/skills/host.md`.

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
4. **Run it for real.** Start the app on the local stack and use the change as a person would: the main flow
   twice (the same request again after it ended), cancel, and one failure path; look at the screen at 1440 px. Note
   what you did for the description. Stop the app you started, or restart the one that was running. (On Q6 this
   found two bugs every test had passed.)
5. **The checks.** `python3 scripts/check_before_pr.py` on the **last code commit**. Fix every ❌ and run it again
   until it prints *Ready for review.* Never skip a failing test, mark it skipped or weaken it to get green. A
   failure that is not this change's (it passes on `dev`): run that test alone and the script once more; if it is
   green now, say in the description that it was the unrelated test and was green on re-run. If it stays red, show
   it to the developer and stop: never paste a summary with a ❌ (`pr-ready` fails on it and the merge is blocked).
6. **Board and log** (in this branch):
   - The item's row: *Status* `done #<pr>`, *Updated* today, *Notes* keep the reserved numbers.
   - Progress log: `python3 scripts/ledger.py log --role <role> --item <item> --title "<short title>"` writes a
     new file in `docs/ledger/log/`; fill in what was built, what was tested and what was not, and **After pulling:** steps (e.g. `python3 scripts/setup_local.py`
     applies revision 00NN; restart the app).
   - The spec's status marker for the item.
   Commit `Board: <item> done #<pr>` and push.
7. **Description.** Rewrite the pull request body from `.github/pull_request_template.md`:
   - *What changed*: short, by area (data, API, UI, docs).
   - *How it was tested*: paste the summary block printed by `check_before_pr.py` (from `Checked with` to
     `Not run:`) of the last code commit (only board and log commits may follow it), plus the run for real
     (step 4) and what was not tested.
   - The rules checklist outcome from `/build-item` (done / does not apply).
   - Tick the template's checklist truthfully.
   **describe**. On GitLab keep *How it was tested* at the top: a long description is cut short in the pipeline.
8. **Ready.** **ready**. Wait for the **checks**; on GitHub `test` and `pr-ready`, on GitLab the whole pipeline, must pass on
   the last commit (after editing a description on GitLab: **rerun-checks**).
9. **Ask for a review.** Tell the developer to ask a teammate to run `/review-pr <n>`. Merging is the Lead's,
   after the teammate's review has no open findings: never merge it yourself, never use `--admin`. The `dev`
   ruleset needs `test`, `pr-ready` and the code owner's approval anyway (X-67).

## After a review asks for changes

1. Set the row back to `in review #<pr>` (commit `Board: <item> back in review #<pr> (review findings)`).
2. Fix every must-fix, and each should-fix or say in the description why not; each fix gets a test. A fix that
   changes a decision (an ADR, the spec) updates that text too.
3. `git merge origin/dev` if `dev` moved, then steps 4 to 6 again: run it for real, the checks on the last code
   commit, row `done #<pr>`, a line in the Progress log entry.
4. Add a *Review fixes* section to the description (finding → fix → test), replace the summary, and comment on the
   pull request asking the reviewer to run `/review-pr <n>` again.

## Never

- Mark ready with a red check, a missing summary, a summary with a ❌ or from an older commit, or a board row that is
  not `done #<pr>`.
- Merge your own pull request, or ask GitHub to bypass the ruleset.
- Force-push, reset or rewrite history on a shared branch.
