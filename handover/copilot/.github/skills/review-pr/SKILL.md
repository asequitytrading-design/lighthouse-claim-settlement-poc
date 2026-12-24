---
name: review-pr
description: Review a teammate's pull request before a maintainer merges it - check it against its backlog item and the project rules, run every check on its branch locally (including the Postgres tests), and post the findings on the pull request. Anyone may use it. Use when asked to review a pull request ("review #52", "look at the UM5 PR").
---

# Review a pull request

Anyone reviews a teammate's pull request so that everything that must be fixed is found **before** a maintainer
is asked to merge. The reviewer finds and explains; the author fixes.

1. **Not your own.** If the author is the developer (`gh api user --jq .login`), say a teammate must review it.
2. **State.** `gh pr view <n> --json state,title,body,isDraft,mergeable,headRefOid,headRefName,baseRefName,statusCheckRollup,files,reviews`:
   - Already merged? Do not review: say who merged it, whether `test` and `pr-ready` passed on its last commit and
     whether CI on the default branch is green after it; a merge by its author or with a red check is raised with
     a maintainer.
   - Draft? conflicts? `test` and `pr-ready` on the **last** commit.
   - Behind the default branch (`git rev-list --count <head>..origin/<default branch>`) with code changes:
     should-fix "merge it and run the checks again".
   - The pasted summary: all ✅ and from the head (only backlog commits after it); otherwise a must-fix.
3. **What it should do.** The item from the title; its row in `docs/backlog.md` and what the row links.
4. **Read the change.** `gh pr diff <n>`, file by file. For each finding: file:line, what is wrong, why (the item
   or the rule), the fix. Look for: items missing or built differently; every line of
   `.github/skills/build-item/checklist.md`; access (route in `ROUTES`, permission in the service, another
   organization's object → 404, audit); swallowed errors, races, missing validation, a revision that does not
   downgrade, docs that promise more than the code does; a test for each new behaviour, and older tests that a
   rollback below the new revision would break; for background jobs, the checklist's *Background jobs* lines (a
   failure kept as a result, work started again by polling, text in job lists, a limit one engine ignores, a child
   process outliving its job, a dedupe key shared with someone who cannot see the job). Compare moved code with the
   old file (`git show origin/<base>:<old file>`). For a fix, take it out in the review worktree, see its test fail,
   and put it back.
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
   `gh pr review <n> --approve --body-file <file>` ("ready for a maintainer to merge"). A comment is not an
   approval: when nothing must be fixed, approve, and name the should-fix items left open.
8. **Follow-up.** After the author's fixes, review again and check each earlier finding.
9. **Merging (maintainers only).** Merge only when, on the current head: not a draft; no must-fix open; `test` and
   `pr-ready` pass; the summary is all ✅; not behind the default branch with untested changes; the backlog row says
   `done #<n>`. Then approve as code owner and `gh pr merge <n> --squash --delete-branch`; afterwards CI on the
   default branch must pass. Bypassing the branch protection needs another maintainer's explicit OK.

## Never

- Push to the author's branch, merge, or close the pull request (unless the author asks for a specific push). Only a
  maintainer merges (step 9).
- Approve with a failing check or an open must-fix.
