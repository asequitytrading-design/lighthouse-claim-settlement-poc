---
name: next-item
description: Pick up the developer's next item from docs/backlog.md, create its branch and draft pull request, and show what to build. Use when a developer asks what to work on next, wants to start an item (e.g. "start UM5"), or begins a work session.
---

# Pick up the next item

Follow `AGENTS.md`. The backlog table in `docs/backlog.md` on the default branch decides what may be worked on.

## Steps

1. **Who.** The developer is the GitHub login of `gh api user --jq .login`. Backlog rows whose *Owner* is that
   login (with or without `@`) are theirs.
2. **Up to date.** Stop if the working tree has uncommitted changes (show them; ask to commit or stash). Find the
   default branch (`gh repo view --json defaultBranchRef --jq .defaultBranchRef.name`), switch to it and
   `git pull --prune`. Install what changed: `python -m pip install -e '.[dev,platform,app]'` when
   `pyproject.toml` changed, `npm ci` in `apps/lighthouse_demo/web` when its lock file changed.
3. **Already running?** `gh pr list --author @me`: if one of the developer's pull requests is open, suggest
   finishing it first (`ready-for-review`) instead of starting another. While it waits for review, prefer an item
   that does not build on what it adds; one that would use its new parts waits for its merge.
4. **Candidates.** From the backlog, list the developer's rows with status `open` or `claimed`. Read *Notes* for
   prerequisites ("after UM2"): met only when that row is `done #<pr>`. Show item, what, ready or waiting (on what,
   whose).
   - If the developer named an item, use it, but stop if it is not theirs or is waiting; say who has it or what
     it waits for. Never build around someone else's item.
   - Otherwise propose the first ready item and ask before going on.
   - If nothing is ready, say what each waits for; suggest `review-pr` on a teammate's open pull request. Stop.
5. **What to build.** Read the item's row, any document or issue it links (in a spec: the item's section, the decisions,
   data and API it uses, the rules for every item, and the implementation plan it names), and its *Notes* (reserved revision or
   decision numbers: use exactly those). Ask the developer for anything unclear before building.
6. **Branch.** `git switch -c feat/<item-lowercase>-<short-slug>` (`fix/` for a bug, `docs/` for docs only).
7. **Draft pull request with the backlog row.** Change only the item's row: *Status* `in review #PR`, *Branch*,
   *Updated* today. Commit `<item>: start`, push, `gh pr create --draft --title "<item>: <what will change>"` with
   the body from `.github/pull_request_template.md`. Replace `#PR` with the number, commit, push.
8. **Hand over.** Show the branch, the draft pull request, what to build, and the next step: `build-item`.

## Never

- Start an item that is not in the backlog in the developer's name, or one whose prerequisite is not `done`.
- Change a shared cloud workspace (deploys, migrations, jobs, app starts) without the maintainers' agreement.
- Put credentials, client data, e-mail addresses or workspace identifiers into git or a pull request.
