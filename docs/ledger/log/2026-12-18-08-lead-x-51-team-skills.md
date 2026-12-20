# 2026-12-18 (Lead: X-51 team skills)

- **For everyone, once:** add `My role: TL` (or `SDE3`, `Lead`) to your git-ignored `CLAUDE.local.md`. Then in Claude Code: `/next-item` → `/build-item` → `/ready-for-review` → ask a teammate for `/review-pr <n>` → when it has no open must-fix and CI is green, ask the Lead to merge → `/after-merge`. Details: `.claude/skills/README.md`.
- **Changed rule:** authors no longer merge their own pull requests; a teammate reviews with `/review-pr`, the Lead merges. New check `pr-ready`: a ready pull request into `dev` needs the all-✅ `check_before_pr.py` summary and its row at `done #<pr>` (drafts, `Board:`, reverts pass).
