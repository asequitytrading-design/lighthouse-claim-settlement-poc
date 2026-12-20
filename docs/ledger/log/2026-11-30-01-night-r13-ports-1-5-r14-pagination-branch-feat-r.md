# 2026-11-30 (night: R13 ports 1-5, R14 pagination; branch `feat/r13-r14-ports-pagination`)

- Unattended session while the user slept. Nothing merged, deployed, approved or started on
  Databricks. Branch `chore/demo-fallback-ledger`: ledger tidy-up (+ fallback screenshots when the
  workspace quota allowed). Branch `feat/r13-r14-ports-pagination` (rebased on it): 375 tests offline.
- R13 step 3 PlatformStore: `platform/queries.py` (named queries) + `platform/dialect.py`
  (databricks, postgres, snowflake; `platform.dialect`); `api/services.py`, `api/evaluations.py`,
  `api/datasets.py`, dashboard window SQL now free of Databricks-only SQL.
- R13 step 1 DatasetStore: Alembic **0008** `eval_dataset_snapshot`; each saved version writes its
  records (best effort, SKIPPED until 0008); versions/compare by ref `v<n>` (own) or `d<n>` (Delta,
  optional extra for older versions). `/api/datasets/{name}/diff` takes refs (bare ints = Delta).
- R13 step 2 UsageSource (`platform.usage_source`: `databricks_system_table` | `none`): CLI
  `platform usage sync`, verification and notebooks 04/05 use it.
- R13 step 4 ToolProvider (`platform.tool_provider`: `databricks_managed_mcp` | `mcp_servers` +
  URLs); step 5 Identity (`platform.identity`: `databricks_apps` | `oidc_header` | `none`).
- R14: shared `Pagination` (10/25/50/100, prev/next, x-y of N) on 15 lists; server paging for
  evaluation runs (`/api/evals/runs?limit&offset&filters` -> total + facets) and drill-down calls
  (`/api/dashboard/calls`). Checked in headless Chrome against a fake backend (37 runs: 1-10 of 37,
  page 2, size 25, BLOCKED filter 1-12 of 12; calls 1-10 of 32).
- Docs: portability map 1.1.0, ADR-021 addendum, ADR-022, KPIs, CLAUDE.md rules.
- Found: the Free Edition workspace hit its **daily compute limit** around 01:00 IST on 2026-11-30
  ("hit your free daily limit"); warehouse queries failed until the reset. Watch usage on demo day.
