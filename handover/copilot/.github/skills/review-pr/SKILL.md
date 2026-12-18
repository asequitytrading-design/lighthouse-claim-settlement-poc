---
name: review-pr
description: Review a teammate's pull request before a maintainer merges it - check it against its backlog item and the project rules, run every check on its branch locally (including the Postgres tests), and post the findings on the pull request. Anyone may use it. Use when asked to review a pull request ("review #52", "look at the UM5 PR").
---

# Review a pull request

Anyone reviews a teammate's pull request so that everything that must be fixed is found **before** a maintainer
is asked to merge. The reviewer finds and explains; the author fixes.

1. **Not your own.** If the author is the developer (`gh api user --jq .login`), say a teammate must review it.
2. **State.** `gh pr view <n> --json title,body,isDraft,mergeable,headRefName,baseRefName,statusCheckRollup,files`:
   draft? conflicts? `test` and `pr-ready` results.
3. **What it should do.** The item from the title; its row in `docs/backlog.md` and what the row links.
4. **Read the change.** `gh pr diff <n>`, file by file. For each finding: file:line, what is wrong, why (the item
   or the rule), the fix. Look for: items missing or built differently; every line of
   `.github/skills/build-item/checklist.md`; access (route in `ROUTES`, permission in the service, another
   organization's object → 404, audit); swallowed errors, races, missing validation, a revision that does not
   downgrade, docs that promise more than the code does; a test for each new behaviour, and older tests that a
   rollback below the new revision would break.
5. **Run it** in a separate worktree:
   ```
   git fetch origin pull/<n>/head:review-<n>
   git worktree add ../review-<n> review-<n>
   cd ../review-<n> && python3 scripts/check_before_pr.py
   ```
   (For UI changes, link `apps/lighthouse_demo/web/node_modules` from your clone first.) A test that passes on the
   default branch and fails here is this change's. Remove the worktree afterwards.
6. **Secrets and identifiers.** Search the diff for e-mail addresses, workspace hosts, tokens; any hit must be
   fixed.
7. **Write the review**: **Must fix before merge**, **Should fix**, **Notes**, **Checked** (what you ran, the
   `check_before_pr.py` summary, what you did not check). Show it to the developer, then post it:
   `gh pr review <n> --request-changes --body-file <file>` when anything must be fixed, otherwise
   `gh pr review <n> --approve --body-file <file>` ("ready for a maintainer to merge").
8. **Follow-up.** After the author's fixes, review again and check each earlier finding.

## Never

- Push to the author's branch, merge, or close the pull request (unless the author asks for a specific push).
- Approve with a failing check or an open must-fix.
