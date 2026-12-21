# 2026-12-18 (Lead: X-52 Copilot kit, hand-over v3)

- The client's repository (from the hand-over zip) works with GitHub Copilot: `handover/copilot/` goes to the zip's root (`AGENTS.md`, `.github/copilot-instructions.md`, `.github/skills/` with the same five skills on `docs/backlog.md`, workflows `ci.yml`, `pr-ready.yml`, `copilot-setup-steps.yml`, template, `docs/kpis.md`, `docs/decision-log.md`, `.gitignore`). `check_before_pr.py` (now finds the base branch itself) and `pr_ready_check.py` (`BOARD_FILE`) ship too.
- **New rule for everyone:** a change to `CLAUDE.md`, `.claude/skills/`, the two check scripts or our pull request template makes the same change in `handover/copilot/` in the same pull request; `pr-ready` fails otherwise (label `no-kit-change` when it does not apply to the client).
- Hand-over zip **v3** built from this branch, tested unzipped, committed in `handover/releases/`.
