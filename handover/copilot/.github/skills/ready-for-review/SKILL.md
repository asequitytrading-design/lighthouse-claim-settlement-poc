---
name: ready-for-review
description: Make the current item's pull request ready for a teammate's review - merge the default branch, run scripts/check_before_pr.py until every check is green, fill the description with the check summary, set the backlog row to done and add the progress entry, then mark it ready. Use when a developer says the item is built, asks to open or finish the pull request, or asks for a review.
---

# Ready for review

1. **Item** as in `build-item` (branch → item; the row is the developer's). Stop on the default branch.
2. **Everything committed.** Commit what belongs to the item (`<item>: <what>`); never commit `.env`,
   `config/environments/*.local.yaml` or other local files.
3. **Up to date.** `git fetch origin && git merge origin/<default branch>`. In `docs/backlog.md` keep both sides of
   a conflict (all rows, all progress entries). Other conflicts: resolve with the developer, never by dropping a
   teammate's change. If a revision number collides, renumber yours and update *Notes*.
4. **Run it for real** on the local stack, as a person would: the main flow twice, cancel, one failure path, the
   screen at 1440 px. Stop an app you started; restart one that was running.
5. **The checks.** `python3 scripts/check_before_pr.py` on the last code commit. Fix every ❌ and run it again until
   it prints *Ready for review.* Never skip, mark skipped or weaken a failing test to get green. A failure that is
   not this change's (it passes on the default branch): run that test alone and the script again; if green now, say
   so in the description; if it stays red, show it and stop. Never paste a summary with a ❌.
6. **Backlog** (in this branch): the item's row *Status* `done #<pr>`, *Updated* today; a *Progress* entry at the
   top: date, item, what was built, what was tested and not, steps after pulling (e.g. apply revision 00NN).
   Commit `Backlog: <item> done #<pr>`, push.
7. **Description** from `.github/pull_request_template.md`: *What changed* by area; *How it was tested* with the
   summary block printed by `check_before_pr.py` (from `Checked with` to `Not run:`) of the last code commit, plus
   the run for real; the checklist outcome from `build-item`. `gh pr edit <n> --body-file <file>`.
8. **Ready.** `gh pr ready <n>`; `gh pr checks <n> --watch`: `test` and `pr-ready` must pass on the last commit.
9. **Ask for a review**: a teammate runs `review-pr <n>`. A maintainer merges once nothing must be fixed. Never
   merge it yourself.

## After a review asks for changes

1. Set the row back to `in review #<pr>`.
2. Fix every must-fix (and each should-fix, or say why not), each with a test.
3. Merge the default branch if it moved; steps 4 to 6 again.
4. Add a *Review fixes* section to the description (finding → fix → test), replace the summary, and ask the
   reviewer to run `review-pr <n>` again.

## Never

- Mark ready with a red check, a missing summary, a summary with a ❌ or from an older commit, or a backlog row that
  is not `done #<pr>`.
- Merge your own pull request, or bypass the branch protection.
- Force-push, reset or rewrite history on a shared branch.
