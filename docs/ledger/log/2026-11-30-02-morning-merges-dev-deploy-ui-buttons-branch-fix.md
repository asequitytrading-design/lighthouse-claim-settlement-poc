# 2026-11-30 (morning: merges, dev deploy, UI buttons; branch `fix/ui-button-consistency`)

- CLAUDE.md rules from this session: shared `btn` variants and verb-first labels; no demo /
  synthetic wording in the UI (docs keep it; demo scripts updated with label changes); migrations
  applied with or before the deploy that ships them, notebook 02 revision table and upgrade steps kept
  current; probe the warehouse on Free Edition; admin error details come with R4. PR #11 merged.
- Same branch: sidebar subtitle "Agentic Platform" (no demo / synthetic-data wording anywhere in the
  UI; the user calls it out live; docs unchanged); menu order Playground, Prompt Registry,
  Evaluations, Dashboard, **Claims Copilot**, Developer CLI; "+ New copilot chat" removed: the
  Claims Copilot menu item starts a new conversation, past ones stay listed below
  (`docs/demo-script.md` steps 3 and 5 reworded). Kept: "synthetic starter bundle" (Environments
  roadmap concept) and the new-prompt skeleton text sent to models.
- User-facing errors (ADR-023), same branch: the user saw bare 500s on Dashboard and Evaluation run
  (cause: the daily compute limit). `api/errors.py` catalogue (daily limit, rate limit, warehouse,
  Lakebase, sign-in, permission, setup incomplete/migration, not published, registry, model, tools,
  time-out, unreachable, configuration, fallback) → polite notice with a log reference; handlers for
  every unhandled exception, 5xx HTTPException and chat stream; `ErrorNotice` + `ApiError`/`noticeOf`
  in the web app replace every inline error text (13 pages/dialogs + chat). Dataset listing no longer
  hides a failed Unity Catalog read (returns `notice`). Verified against the real locked workspace on a
  local server: Dashboard, Evaluations, run page and Datasets show the amber notice, no raw text.
  KPIs in `docs/metrics.md`, CLAUDE.md rule, portability map 1.1.1, `tests/test_api_errors.py` (22).
- #9 and #10 squash-merged to `main` (admin bypass, user OK); #10 conflict in this ledger resolved
  by merging `main` into the branch (CI green before merge).
- Notebook 02: revision table (0001-0008), *Apply pending migrations* cell (upgrade to head, prints
  restore points), round-trip note now names 0008; notebook 00 step 1 and
  `docs/deployment-runbook.md` (A6): upgrading an existing deployment.
- `databricks bundle deploy -t dev` from `864596f`; 0008 blocked by the daily limit (see Resume).
- `fix/ui-button-consistency`: `btn` in `ui.tsx` gets one base (same height via border on every
  variant, `px-3 py-1.5`, `gap-1.5`, `font-medium`, `whitespace-nowrap shrink-0`, 14 px icons) and new
  `approve`, `reject`, `back` variants; hand-rolled buttons moved to it (Publish, approve/reject
  submit, Compare runs, Review version, Playground Run, back links, plain `text-accent` links).
  Checked in headless Chrome with the fake backend: every page button 34 px, none wraps.
  Not touched: sidebar/nav, icon-only and segmented toggle buttons (own styles by design); model
  names wrap in the runs table (column width, not a button).
