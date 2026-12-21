# 2026-11-29 (demo UI: Prompt Registry, Evaluations, Playground, Dashboard; ADR-020)

- Branch `feat/ui-registry-evals-dashboard` (not committed yet). Sidebar: Playground, Claims
  Copilot, Prompt Registry, Evaluations, Dashboard. Registry review/approve/publish from the UI
  (publish = separate gated step), Playground on published prompts only (`@champion`, server-side
  template, contract check), MLflow-style evaluations (traces + rationales, compare), dashboard
  with the Lakeview filters and drill-down. Demo script steps 8-11 rewritten. 340 tests offline.
- Live (dev workspace, read-only): `claim_settlement_review` v4/v3 pending, `@champion` unset;
  v4 + run `1ee28c79` passes all 7 evidence checks (approve live in demo step 9b; do not approve
  before). Registry list ~20 s cold; traces 16-45 s cold; dashboard first load ~3.7 s, then every window/filter 2-5 ms (one cached 90-day window, stale-while-revalidate). Sidebar collapsible (button or `[`).
- Later the same day: register new versions and run evaluations from the UI (`api/jobs.py`: CLI
  `eval --json` in a child process, queue, cancel, progress, finish notices), next-step banner per
  version, side-by-side compare with captions, responsive tables, Developer CLI page. 346 tests.
  Verified live: job path end to end with a nonexistent version (fails in 8 s, real error shown;
  nothing written). No real evaluation was started by Claude (would add runs to the dev data).
- Evening: use cases view (specs read-only), New prompt for a use case, Playground Published / In
  development with variables and gate check, Test in Playground from the registry, datasets (golden
  sets + UC evaluation datasets: create, add records, evaluate on a selected dataset), fixed
  `mlflow:` dataset lookup on Databricks. Use case 2 `claim_evidence_request` registered (v1, v2) and
  evaluated (recorded); use case 3 doc `docs/demo-usecase-intake-triage.md` (prompts, 5-record
  dataset + 3 incremental rows). Creating the UC dataset `claim_intake_triage_demo` was blocked by
  the permission check: create it from the UI before the demo.
- Late: dataset versions (Alembic 0007 `eval_dataset_change`; edit/delete/add records with a note,
  Versions tab, Compare side by side, runs record the dataset digest). Migration 0007 applied by the
  user (dev prefix at 0007). Use case 2 recorded in UC: v1 run `58c0676a` BLOCKED (gates 0%, 6
  cases), v2 run `9a098990` READY 100%; both versions pending review (user reviews/publishes v2). Use case 3 prompts verified: v1 BLOCKED, v2 READY 93.7% (golden
  set, unrecorded drafts). Fixed: offline tests could reach the real warehouse through the new SQL
  writer (now refused when reads are injected).
- Night: user created `claim_intake_triage_demo` from the UI (v1). Consistency checks dataset /
  prompt / use case everywhere (errors block, warnings explain; API + UI). Dataset dialog picks the
  use case from the records.
- Datasets UX: one searchable table (use case / kind filters, sort, records, version, last change
  from the change log), full-width detail with back link; golden sets read-only by design with
  "Copy to an editable dataset"; dataset names unique per use case (case-insensitive, checked as
  you type and on the server).
- 2026-11-30: Roadmap pages in the UI (sidebar "Roadmap": Use case studio R11/R2, Scorer library
  R3, Agents R6, Access & roles R4, Environments R9/R10/R5), each with a "Coming soon · work in
  progress" banner, capabilities, "available today" links and static previews stamped "Preview ·
  not live" (no backend calls). Demo script: "Broader picture" step after step 11.
- 2026-11-30: Use cases page as a table (prompt latest/published, golden set, scorers, latest run;
  one query each for golden sets and latest runs) with a detail modal: version selector (default
  latest) showing that version's latest result (verdict, per-criterion pass rates, runs) next to the
  scoring rules. Run evaluation from the Evaluations page now chooses use case → version (latest by
  default) → dataset. Warm-up primes use cases and datasets (cold list ~40 s, warm ~30 ms).
- 2026-11-30: `lighthouse platform app grants --authoring` (prompt schema MANAGE/CREATE, marketplace
  MODIFY, experiment CAN_EDIT for the app identity) so approve/publish, register, datasets and
  evaluation jobs work on Databricks Apps; eval jobs pass PYTHONPATH (Apps imports from `src/`).
- Open (superseded by --authoring once applied): the Apps service principal lacks `MANAGE` on the prompt schema and experiment edit rights,
  so approve/publish only work in the local app (decision pending: grant, or present the
  governance steps from `run_local.sh`). New pages have no fallback screenshots yet.
