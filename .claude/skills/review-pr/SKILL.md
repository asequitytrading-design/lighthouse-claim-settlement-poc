---
name: review-pr
description: Review a teammate's pull request into dev before it goes to the Lead for merging - check it against its spec and the project rules, run every check on its branch locally (including the Postgres tests), and post the findings on the pull request. Any role may use it. Use when asked to review a pull request ("review #152", "look at the UM2 PR").
---

# Review a pull request

Any role reviews any teammate's pull request. The goal: everything that must be fixed is found and fixed
**before** the Lead is asked to merge. The reviewer finds and explains; the author fixes.

## Steps

1. **Who.** Role as in `.claude/skills/role.md`. If the pull request is the developer's own, say that a
   teammate must review it and stop (they may still run `python3 scripts/check_before_pr.py`).
2. **State.** `gh pr view <n> --json title,body,isDraft,mergeable,headRefName,baseRefName,statusCheckRollup,files`.
   Note: draft? base `dev`? conflicts? CI `test` and `pr-ready` results. A draft can be reviewed, but say it is
   not ready yet.
3. **What it should do.** Item from the title (`<item>: ...`); read its board row and its spec section with the
   decisions and the definition of done.
4. **Read the change.** `gh pr diff <n>`. Go file by file. For each finding note file:line, what is wrong, why
   (the spec line or rule), and the fix. Look in particular for:
   - spec items missing or built differently from the decisions;
   - every rule in `.claude/skills/build-item/checklist.md`;
   - access: route in `ROUTES`, permission checked in the service, another org's object → 404, audit;
   - correctness: errors swallowed, races, missing validation, a revision that does not downgrade, docs that
     promise what the code does not do;
   - tests: does each new behaviour have one; would an older test break (rollback below the new revision).
5. **Run it.** In a separate worktree, never on the reviewer's own branch:
   ```
   git fetch origin pull/<n>/head:review-<n>
   git worktree add ../review-<n> review-<n>
   cd ../review-<n> && python3 scripts/check_before_pr.py
   ```
   (For UI changes link `apps/lighthouse_demo/web/node_modules` from the main clone first and remove the link
   afterwards.) Compare a failing test with `dev`: if it passes on `dev` and fails here, it is this change's.
   For UI changes, optionally run the app from the worktree on another port and look at the screen at 1440 px.
   Remove the worktree when done: `git worktree remove ../review-<n> && git branch -D review-<n>`.
6. **Names and secrets.** `gh pr diff <n> | grep -nE` for e-mail addresses, workspace hosts, tokens and people's
   names. Any hit is a must-fix.
7. **Write the review**, grouped:
   - **Must fix before merge** (blocks): failing checks, spec gaps, rule breaks, security, data loss.
   - **Should fix** (the author decides, says why if not).
   - **Notes** (optional, small).
   - **Checked**: what you ran and the results (paste the `check_before_pr.py` summary), what you did not check.
   Show it to the developer first. Then post it: `gh pr review <n> --request-changes --body-file <file>` when
   anything must be fixed, otherwise `gh pr review <n> --approve --body-file <file>` ("ready for the Lead to
   merge"). GitHub does not allow approving your own pull request; use `--comment` there.
8. **Follow-up.** When the author pushes fixes, run `/review-pr <n>` again and check each earlier finding.

## Never

- Push to the author's branch, merge, or close the pull request (unless the author asks for a specific push).
- Approve with a failing check or an open must-fix.
- Put a person's name in the review; use roles.
