---
name: build-item
description: Build the current backlog item on its feature branch as its row and linked documents describe, checking every project rule in checklist.md as it goes. Use after next-item, or when a developer asks to implement, continue or finish the item of their current branch.
---

# Build the item

## Before writing code

1. **Item.** From the branch name (`feat/um5-...` → `UM5`); its row in `docs/backlog.md` must belong to the
   developer (`gh api user --jq .login`) with status `in review #<pr>`. On the default branch or a branch without
   an item, stop and suggest `next-item`.
2. **Read** the item's row and what it links, the newest *Progress* entries, and `AGENTS.md`. Read the `AGENTS.md` of each module you will change (core, api, web, worker). Read the code you
   will change before changing it; match its style.
3. **Plan** in a short list: files, the revision (only the number reserved in *Notes*), routes, permissions,
   notices, UI parts, tests, docs. Show it and go on unless the developer objects.

## While building

- Work through `checklist.md` (same folder): each line done, or "does not apply" with the reason. Keep the list;
  it goes into the pull request description.
- Write tests with the code: unit tests, and `tests/test_postgres_platform.py` for platform SQL or a revision
  (upgrade and downgrade; older tests that roll back below the new revision must still pass).
- Commit in small steps (`<item>: <what>`) and push; the draft pull request updates.
- Run the affected tests as you go; never claim a result you did not see.
- When something is unclear or a rule conflicts with the request, stop and ask; do not guess on access, data or
  anything a user sees.

## When the code is complete

1. **Run it for real** on the local stack, as a person would: the main flow, the same request again after it ended,
   cancel, one failure path, and the screen at 1440 px. Tests alone miss what this run finds.
2. Say what was built, list the checklist outcomes, and name what was not tested. Docs claim only what is true
   where they run.

Next step: `ready-for-review`.

## Never

- Edit a merged Alembic revision; use another number than the one reserved.
- Commit credentials, client data, e-mail addresses or workspace identifiers.
- Let users upload Python code (scorers stay declarative: rubric + LLM judge).
- Approve or publish prompts or scorers on anyone's behalf.
