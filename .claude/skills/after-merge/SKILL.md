---
name: after-merge
description: Clean up after the developer's pull request was merged into dev - delete the branch, pull dev, run setup_local, and show what the merge unblocked on the Work board. Use when a developer says their pull request was merged or asks what to do after a merge.
---

# After the merge

1. **Merged?** `gh pr view <n> --json state,mergedAt,mergedBy,statusCheckRollup` (or find the developer's latest
   pull request). If it is not `MERGED`, say what it waits for (review, CI, the Lead's approval) and stop. If it was
   merged by its author, or with a red `test` or `pr-ready`, say so: the developer tells the Lead (X-67).
   Then wait for CI on `dev` (`gh run list --branch dev --limit 1`, `gh run watch <id>`): it must pass; if not,
   tell the Lead at once (a revert is a pull request, see *Rollback*).
2. **Clean up.** `git switch dev && git pull --prune && git branch -D <branch>` (`-D`: squash merges make `-d`
   refuse). Remove review worktrees left over (`git worktree list`).
3. **Bring the stack up to date.** `python3 scripts/setup_local.py` (applies new revisions, rebuilds the UI).
   Restart the app if it was running. If setup reports *Not ready*, show the failed lines.
   The developer's other open branches are now behind `dev`: before asking for their merge, merge `dev` into each
   and run `check_before_pr.py` again.
4. **Check the board.** The merged item's row on `dev` must say `done #<n>`; if not, tell the developer (a
   board-only pull request fixes it).
5. **What is next.** `python3 scripts/ledger.py status`; list board items whose *Notes* waited on the merged item ("after UM2") with their owners:
   tell the developer whom to let know. Then suggest `/next-item` for their own next item, or `/review-pr` on a
   teammate's open pull request (`gh pr list --base dev`).
