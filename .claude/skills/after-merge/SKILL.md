---
name: after-merge
description: Clean up after the developer's pull request was merged into dev - delete the branch, pull dev, run setup_local, and show what the merge unblocked on the Work board. Use when a developer says their pull request was merged or asks what to do after a merge.
---

# After the merge

1. **Merged?** `gh pr view <n> --json state,mergedAt` (or find the developer's latest pull request). If it is not
   `MERGED`, say what it waits for (review, CI, the Lead) and stop.
2. **Clean up.** `git switch dev && git pull --prune && git branch -D <branch>` (`-D`: squash merges make `-d`
   refuse). Remove review worktrees left over (`git worktree list`).
3. **Bring the stack up to date.** `python3 scripts/setup_local.py` (applies new revisions, rebuilds the UI).
   Restart the app if it was running. If setup reports *Not ready*, show the failed lines.
4. **Check the board.** The merged item's row on `dev` must say `done #<n>`; if not, tell the developer (a
   board-only pull request fixes it).
5. **What is next.** `python3 scripts/ledger.py status`; list board items whose *Notes* waited on the merged item ("after UM2") with their owners:
   tell the developer whom to let know. Then suggest `/next-item` for their own next item, or `/review-pr` on a
   teammate's open pull request (`gh pr list --base dev`).
