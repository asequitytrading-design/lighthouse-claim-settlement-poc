---
name: after-merge
description: Clean up after the developer's pull request was merged - delete the branch, pull the default branch, reinstall what changed, and show what the merge unblocked in docs/backlog.md. Use when a developer says their pull request was merged or asks what to do after a merge.
---

# After the merge

1. **Merged?** `gh pr view <n> --json state,mergedAt,mergedBy,statusCheckRollup`. If not `MERGED`, say what it
   waits for and stop. Merged by its author or with a red check: tell a maintainer. Then CI on the default branch
   must pass (`gh run list --branch <default branch> --limit 1`); if not, tell a maintainer at once.
2. **Clean up.** Switch to the default branch, `git pull --prune`, `git branch -D <branch>` (squash merges make
   `-d` refuse). Remove left-over review worktrees (`git worktree list`).
3. **Up to date.** Reinstall when `pyproject.toml` or the UI lock file changed; apply new Alembic revisions to
   local databases (`lighthouse --profile <profile> platform db upgrade`); restart a running app. The developer's
   other open branches are now behind: merge the default branch into each and run the checks again before asking
   for their merge.
4. **Backlog.** The merged item's row must say `done #<n>`; if not, a backlog-only pull request fixes it.
5. **What is next.** List rows whose *Notes* waited on the merged item, with their owners: tell the developer
   whom to let know. Suggest `next-item`, or `review-pr` on a teammate's open pull request.
