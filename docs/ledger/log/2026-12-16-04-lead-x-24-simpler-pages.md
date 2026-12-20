# 2026-12-16 (Lead: X-24 simpler pages)

- Home shows its score cards first for every role (this replaces the order chosen in AC13); Review & Publish and
  Observability also start with their cards.
- One short line per page, the rest behind an info button (`InfoButton`, `info` of `Page`); footnotes about files and
  commands removed, names no longer repeated, fewer columns, so that no table is cut off at 1440 px.
- Shared `Stat` and `Verdict` in `ui.tsx` replace three separate score cards. No API change.
