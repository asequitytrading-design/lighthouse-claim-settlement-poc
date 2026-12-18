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
4. **The checks.** `python3 scripts/check_before_pr.py`. Fix every ❌ and run it again until it prints *Ready for
   review.* Never skip, mark skipped or weaken a failing test to get green; if a failure is not caused by this
   change, show it and stop.
5. **Backlog** (in this branch): the item's row *Status* `done #<pr>`, *Updated* today; a *Progress* entry at the
   top: date, item, what was built, what was tested and not, steps after pulling (e.g. apply revision 00NN).
   Commit `Backlog: <item> done #<pr>`, push.
6. **Description** from `.github/pull_request_template.md`: *What changed* by area; *How it was tested* with the
   summary block printed by `check_before_pr.py` (from `Checked with` to `Not run:`) plus checks by hand; the
   checklist outcome from `build-item`. `gh pr edit <n> --body-file <file>`.
7. **Ready.** `gh pr ready <n>`; `gh pr checks <n> --watch`: `test` and `pr-ready` must pass.
8. **Ask for a review**: a teammate runs `review-pr <n>`. A maintainer merges once nothing must be fixed. Never
   merge it yourself.

## Never

- Mark ready with a red check, a missing summary, or a backlog row that is not `done #<pr>`.
- Force-push, reset or rewrite history on a shared branch.
