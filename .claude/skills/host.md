# GitHub or GitLab: which commands (shared by the team skills)

Look at the remote of the clone: `git remote get-url origin`. `github.com` → use `gh`; anything else → the company's
GitLab, use `glab`. A *pull request* in the skills is a *merge request* on GitLab; a check run is a *pipeline*. In a board row
and in a title a GitHub number is `#<n>` and a GitLab number `!<n>`: GitLab counts from 1 again, so never turn one into the other.

The skills name an operation in **bold**; run the line of your host.

| Operation | GitHub | GitLab |
|---|---|---|
| **list-open** | `gh pr list --base dev` | `glab mr list --target-branch dev` |
| **create-draft** | `gh pr create --draft --base dev --title "..." --body-file <file>` | `glab mr create --draft --target-branch dev --title "..." --description-file <file> --yes` |
| **view** | `gh pr view <n> --json state,title,body,isDraft,mergeable,mergeStateStatus,headRefOid,headRefName,baseRefName,statusCheckRollup,files,reviews,author,mergedBy,mergedAt` | `glab mr view <n> -F json` |
| **diff** | `gh pr diff <n>` | `glab mr diff <n>` |
| **fetch** | `git fetch origin pull/<n>/head:review-<n>` | `git fetch origin merge-requests/<n>/head:review-<n>` |
| **describe** (replace the description) | `gh pr edit <n> --body-file <file>` | `glab mr update <n> --description-file <file>` |
| **label** | `gh pr edit <n> --add-label <label>` | `glab mr update <n> --label <label>` |
| **ready** | `gh pr ready <n>` | `glab mr update <n> --ready`, then **rerun-checks**: marking ready starts no pipeline, and `pr-ready` is red for a draft |
| **checks** (of the last commit) | `gh pr checks <n> --watch` | `glab api projects/:id/merge_requests/<n>/pipelines`: the first entry, its `sha` the head, its `status` `success` |
| **rerun-checks** (after editing a description or label) | starts by itself | `glab ci run --mr -b <branch>` |
| **dev-checks** | `gh run list --branch dev --limit 1`, then `gh run watch <id>` | `glab ci list --ref dev -P 1`, then `glab ci status --branch dev --wait` |
| **finding** (must be answered) | part of the review below | `glab mr note create <n> -m "..."` (a thread: the merge waits until it is resolved) |
| **request-changes** | `gh pr review <n> --request-changes --body-file <file>` | one **finding** per must-fix, and no approval (`glab mr revoke <n>` takes an earlier one back) |
| **comment** | `gh pr review <n> --comment --body-file <file>` | `glab mr note create <n> --resolvable=false -m "..."` |
| **approve** | `gh pr review <n> --approve --body-file <file>` | `glab mr note create <n> --resolvable=false -m "Reviewed at <head sha>. ..."`, then `glab mr approve <n> --sha <head sha>` |
| **approvals** | `reviews` of **view** | `glab api projects/:id/merge_requests/<n>/approvals` (`approved_by`) |
| **merge** into `dev` (Lead) | `gh pr merge <n> --squash --delete-branch` | `glab mr merge <n> --sha <head sha> --squash --remove-source-branch --auto-merge=false --yes` |

On GitLab:

- An approval stays when more commits arrive. It counts only when the reviewer's `Reviewed at <sha>` note names the head,
  or only board and log commits follow that commit.
- An author may be able to approve their own merge request. That approval never counts.
- `glab mr merge` sets *merge when the pipeline succeeds* unless it is told `--auto-merge=false`.
- Merging `dev` into `main` keeps the commits: no `--squash`, no `--remove-source-branch`.
