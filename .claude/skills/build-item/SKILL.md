---
name: build-item
description: Build the current board item on its feature branch exactly as its spec says, checking every project rule in checklist.md as it goes. Use after /next-item, or when a developer asks to implement, continue or finish the item of their current branch.
---

# Build the item

## Before writing code

1. **Role and item.** Role as in `.claude/skills/role.md`. The item comes from the branch name
   (`feat/um2-...` → `UM2`); its row must be in the role's name with status `in review #<pr>`. If the branch is
   `dev`, `main` or has no item, stop and suggest `/next-item`.
2. **Read** the item's spec section, every decision it names, the spec's data, API and *Rules for every item*, the item's
   part of the implementation plan (`docs/plan-*.md`) if there is one, the newest Progress log entries
   (`python3 scripts/ledger.py status --role <role>` names them), and
   `CLAUDE.md`. Read the `AGENTS.md` of each module you will change (core, api, web, worker). Read the code you will change before changing it; match its style.
3. **Plan** in a short list: files, the revision (only the number reserved on the board), routes, permissions,
   notices, UI parts, tests, docs. Show it to the developer and go on unless they object.

## While building

- Work through `checklist.md` (same folder). Each line is either done or "does not apply" with a reason; keep that
  list, it goes into the pull request description.
- Write the tests with the code: unit tests, and `tests/test_postgres_platform.py` for anything that touches
  platform SQL or a revision (including upgrade and downgrade; an older test that rolls back below your
  revision must still pass).
- Commit in small steps with messages `<item>: <what>`; push to the branch (the draft pull request updates).
- Run the affected tests as you go. Before saying a step is done, run them; never claim a result you did not see.
- A new revision (platform or operational store): run `python3 scripts/setup_local.py` so the local databases are
  at head, and say so in the Progress log's *After pulling*.
- After a scripted edit of several files, check that each change landed (`git diff --stat`, a `grep`): a script
  that stops halfway leaves the rest undone without a sign.
- When the spec is unclear or a rule conflicts with it, stop and ask the developer (and suggest asking the Lead);
  do not guess on access, data or anything a client sees.

## When the code is complete

1. **Run it for real** on the local stack, as a person would: the main flow, the same request again after it
   ended, cancel, one failure path, and the screen at 1440 px. Tests alone missed bugs that this run found (Q6: a
   finished job answered every later identical request; a follow-up job raised a second finish notice). Stop an app
   you started; restart one that was running.
2. Say what was built against the spec, list the checklist with its outcomes, and name what was not tested.
   Docs and demo scripts claim only what is true where they run (not "survives a restart" where no worker service
   runs).

Next step: `/ready-for-review`.

## Never

- Edit an applied Alembic revision or renumber a merged ADR. Use a different revision or ADR number than the
  one reserved on the board.
- Commit secrets, client data, people's names, e-mails, workspace hosts or IDs.
- Touch Databricks without the Lead's OK; develop and test on the local stack.
- Let a user upload Python code (scorers stay declarative: rubric + LLM judge).
- Approve or publish prompts or scorers on anyone's behalf.
