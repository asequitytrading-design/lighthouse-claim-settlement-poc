# Copilot instructions

Follow `AGENTS.md` at the repository root: the product's limits, the backlog (`docs/backlog.md`), the engineering
rules and how a pull request gets reviewed and merged.

Skills for the whole loop are in `.github/skills/`: `plan-work` (spec, plan and backlog rows), `next-item`, `build-item` (with `checklist.md`),
`ready-for-review`, `review-pr`, `after-merge`, and `databricks-setup` for the workspace (follow
`docs/databricks-with-copilot.md`). Use them when picking up, building, finishing or reviewing an
item. Before any pull request is ready for review, `python3 scripts/check_before_pr.py` must pass and its summary
goes into the description.
