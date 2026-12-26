---
name: next-item
description: Pick up the next board item for the developer's role from docs/ledger/board.md on dev, create its branch and draft pull request, and show its spec. Use when a developer asks what to work on next, wants to start an item (e.g. "start UM2"), or begins a work session.
---

# Pick up the next item

The operations in **bold** are commands of GitHub or GitLab: `.claude/skills/host.md`.

Follow `docs/rules/team-workflow.md` (imported by `CLAUDE.md`). The Work board (`docs/ledger/board.md`) on `dev` decides what may be worked on; `docs/ledger/README.md` says how to read and update it.

## Steps

1. **Role.** Find the role as in `.claude/skills/role.md`.
2. **Up to date.** Stop if the working tree has uncommitted changes (show them; ask the developer to commit or
   stash). Then: `git switch dev && git pull --prune`, then `python3 scripts/setup_local.py`. If setup reports
   *Not ready*, show its failed lines and stop. One exception: the operational store reported at a revision `dev`
   does not have yet, applied from the developer's own open branch, is expected; never downgrade it, and do not
   rebuild the UI under an app that is running from that branch.
3. **Is something already running?** List open pull requests (**list-open**). If one is the
   developer's own and not merged, say so and suggest finishing it first (`/ready-for-review`) instead of
   starting another. One item at a time per person unless the Lead said otherwise. While it waits for review,
   prefer an item that does not build on what it adds (another area, docs); an item that would use its new parts
   waits for its merge instead of copying them.
4. **Candidates.** `python3 scripts/ledger.py status --role <role>` lists the rows whose *Owner* is the role and
   that are not closed; read the newest log entries it names and `docs/ledger/state.md`. For each row, read *Notes*
   for prerequisites ("after UM2", "needs the Lead's OK"): a prerequisite is met only when its row is `done #<pr>`
   (`python3 scripts/ledger.py find <item>` also looks in the archive). Show a short table: item, what, ready or waiting (on what, whose).
   - If the developer named an item, use it, but stop if it is not in their role's name or is waiting:
     say who has it or what it waits for. Never build around someone else's item.
   - Otherwise propose the ready item with the highest *Priority* (`P0`, then `P1`, then `P2`; board order within
     one priority) and ask before going on. A `P2` item waits while its *Notes* say it waits for the team's P0
     and P1 items.
   - If nothing is ready, say what each item waits for and who owns that; suggest `/review-pr` on a teammate's
     open pull request meanwhile. The Lead or the TL can plan more with `/plan-work`. Stop.
5. **Spec.** Find the item's spec (the *What* or *Notes* column, or `grep -rn "<item>" docs/spec-*.md`). Read the
   item's section, its decisions and its definition of done, what its *How to pick up an item* says to read, and the
   item's part of the implementation plan (`docs/plan-*.md`) if the spec names one. Note the shared numbers reserved in *Notes*
   (revision, ADR, coupling map): use exactly those.
6. **Branch.** `git switch -c feat/<item-lowercase>-<short-slug>` from the fresh `dev` (`fix/` for a bug,
   `docs/` for docs only). Never reuse a personal or long-lived branch.
7. **Draft pull request with the board row.** On the branch, change only the item's row: *Status*
   `in review #PR`, *Branch* the branch name, *Updated* today. Commit `<item>: start`, push, then
   **create-draft** with the title `<item>: <what will change>` and the body from
   `.github/pull_request_template.md` (GitLab: `.gitlab/merge_request_templates/Default.md`) (Item and Owner filled in). Replace `#PR` in the row with the number (`#<n>`, on GitLab `!<n>`),
   commit `Board: <item> in review #<n>`, push. Now the team sees the item is taken.
8. **Hand over.** Show: the branch, the draft pull request link, the spec section in short (what to build, the
   decisions, the shared numbers), and the next step: `/build-item`.

## Never

- Start an item that is not on the board in the role's name, or one whose prerequisite is not `done`.
- Touch Databricks (no `databricks` CLI, deploys, jobs, Lakebase or app starts) without the Lead's OK.
- Write a person's name, e-mail, workspace host or ID into git or a pull request.
