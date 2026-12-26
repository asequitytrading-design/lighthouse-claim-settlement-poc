---
name: review-pr
description: Review a teammate's pull request into dev before it goes to the Lead for merging - check it against its spec and the project rules, run every check on its branch locally (including the Postgres tests), and post the findings on the pull request. Any role may use it. Use when asked to review a pull request ("review #152", "look at the UM2 PR").
---

# Review a pull request

The operations in **bold** are commands of GitHub or GitLab: `.claude/skills/host.md`.

Any role reviews any teammate's pull request. The goal: everything that must be fixed is found and fixed
**before** the Lead is asked to merge. The reviewer finds and explains; the author fixes.

## Steps

1. **Who.** Role as in `.claude/skills/role.md`. If the pull request is the developer's own, say that a
   teammate must review it and stop (they may still run `python3 scripts/check_before_pr.py`).
2. **State.** **view** and **checks**.
   - **Already merged?** Then do not review: say who merged it and when (`mergedBy`, `mergedAt`), whether `test`
     and `pr-ready` passed on its last commit, and whether CI on `dev` is green after it
     (**dev-checks**). A merge by its author, or with a red check, is a rule break: tell the
     developer to raise it with the Lead (X-67).
   - Draft? base `dev`? conflicts? `test` and `pr-ready` on the **last** commit (an older green run does not
     count). A draft can be reviewed, but say it is not ready yet.
   - **Behind `dev`?** `git fetch origin && git rev-list --count <head>..origin/dev`. Behind with code changes:
     should-fix "merge `dev` and run the checks again" (the merge on GitHub is then untested together).
   - **The pasted summary** in *How it was tested*: all ✅, and its `at <commit>` is the head or only board/log
     commits follow it. A ❌ or an old summary is a must-fix: `pr-ready` fails on it and the ruleset blocks the merge.
3. **What it should do.** Item from the title (`<item>: ...`); read its board row and its spec section with the
   decisions and the definition of done.
4. **Read the change.** **diff**. Go file by file. For each finding note file:line, what is wrong, why
   (the spec line or rule), and the fix. Look in particular for:
   - spec items missing or built differently from the decisions;
   - every rule in `.claude/skills/build-item/checklist.md`;
   - access: route in `ROUTES`, permission checked in the service, another org's object → 404, audit;
   - correctness: errors swallowed, races, missing validation, a revision that does not downgrade, docs that
     promise what the code does not do;
   - tests: does each new behaviour have one; would an older test break (rollback below the new revision);
   - background jobs: the *Background jobs* lines of the checklist. What the Q6 review found there: a failure kept
     as a result for 30 days, a page that started the failing work again on every poll, text going out through
     job lists and the live stream, a limit only one engine kept, a child process outliving its job, a dedupe key
     that gave a colleague a job they could not open, a kind not registered in the API. Try each on a test.
   - moved code: compare it with the old file (`git show origin/dev:<old file>`), line by line, not only the new file;
   - a fix: take it out in the review worktree and see its test fail, then put it back.
5. **Run it.** In a separate worktree, never on the reviewer's own branch:
   ```
   <the fetch line of your host: **fetch**>
   git worktree add ../review-<n> review-<n>
   cd ../review-<n> && python3 scripts/check_before_pr.py
   ```
   (For UI changes link `apps/lighthouse_demo/web/node_modules` from the main clone first and remove the link
   afterwards.) Compare a failing test with `dev`: if it passes on `dev` and fails here, it is this change's.
   For UI changes, optionally run the app from the worktree on another port and look at the screen at 1440 px.
   Remove the worktree when done: `git worktree remove ../review-<n> && git branch -D review-<n>`.
6. **Names and secrets.** **diff** piped to `grep -nE` for e-mail addresses, workspace hosts, tokens and people's
   names. Any hit is a must-fix.
7. **Write the review**, grouped:
   - **Must fix before merge** (blocks): failing checks, spec gaps, rule breaks, security, data loss.
   - **Should fix** (the author decides, says why if not).
   - **Notes** (optional, small).
   - **Checked**: what you ran and the results (paste the `check_before_pr.py` summary), what you did not check.
   Show it to the developer first. Then post it: **request-changes** when anything must be fixed, otherwise
   **approve** ("ready for the Lead to merge"). Should-fix items left open are named in the approval. A comment is not an approval: when nothing must
   be fixed, approve. Nobody approves their own pull request: use **comment** there.
8. **Follow-up.** When the author pushes fixes, run `/review-pr <n>` again and check each earlier finding.
9. **Merging (the Lead only).** Asked to "merge if all good", the Lead's assistant merges only when every line
   holds on the **current** head, and says which one fails otherwise:
   - at least one teammate (not the author) has approved the current head (**approvals**; on GitLab with the
     `Reviewed at <sha>` note of `host.md`), and on GitLab no thread is unresolved;
   - not a draft; no must-fix open (the newest review of each teammate is an approval, or its findings are
     answered and checked again);
   - `test` and `pr-ready` pass on the last commit; the pasted summary is all ✅ (step 2). On GitLab no tests run for
     a merge request into `dev`: the reviewer's own run of `check_before_pr.py` (step 5), all ✅ for the approved
     commit, is in the review. While the runner takes no jobs (GL7), `pr-ready` cannot run: that run stands in for it;
   - not behind `dev` with code changes, or merged with `dev` and checked again;
   - the board row says `done #<n>` (GitLab: `done !<n>`).

   **Refuse** when one of these lines does not hold, the Lead's own pull request included: say which one, and do
   not merge. No approval or no all-✅ summary for the last commit is never passed over. On GitLab nothing on the
   server enforces this, and an Owner can still press *Merge*: the owners have agreed not to (GL-D6, ADR-064).
   Then the Lead merges (**merge**). On GitHub the Lead first approves, the code owner's approval the ruleset needs. On GitHub the Lead's own pull request (GitHub does not let them approve it)
   needs `--admin`: only after a teammate's review with no open findings, and only with the Lead's explicit OK
   for that pull request. Afterwards: `git switch dev && git pull --prune`, and CI on `dev` must pass.

## Never

- Push to the author's branch, merge, or close the pull request (unless the author asks for a specific push). Only
  the Lead merges (step 9).
- Approve with a failing check or an open must-fix.
- Put a person's name in the review; use roles.
