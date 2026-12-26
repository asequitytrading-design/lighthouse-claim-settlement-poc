# Where things stand

Current state only: short, overwritten when it changes (history goes to `log/`). Last updated 2026-12-20 (X-60).

## Now

- **`dev`** carries everything below; **`main`** was last released 2026-12-15 (#65): about 100 commits behind
  `dev` (access control done, use case studio, AI gateway, users and organizations). A `dev` → `main` release
  is a pull request approved by the Lead.
- **Schema head:** revision 0035 (`0035_people`); 0031 is reserved by AG5 and not yet written.
- **Client hand-over:** zip v8 (2026-12-20, UM4) in `handover/releases/`; nothing has been run from v3-v8 on
  the client's workspace yet (A15-A17).
- **Databricks:** shared workspace kept for demos; nothing runs there without the Lead's OK, and whoever starts
  something stops it (`python scripts/demo_env.py down`). The access-control package has not run there (AC12).
- **Finished plans:** access control (AC0-AC13 except AC12), use case studio (US0-US11), AI gateway (AG0-AG4,
  AG7, B3), users and organizations (UM0-UM4), workspace v2 Track A and Track C.
- **Database (decided 2026-12-20):** Postgres is the platform's relational database, with **pgvector** (embeddings, semantic cache) and **PgQueuer** (background jobs). In the POC phase it runs on **Databricks Lakebase**; once the dev environment is ready it runs on **Amazon RDS for PostgreSQL**, as the target architecture (AWS + Databricks + Kong) says. Locally: `local-postgres`.
- **Monday 2026-12-21:** update the architecture (AWS + Databricks + Kong) with this week's changes (X-65).
- **Current focus (P0):** the app is slow on the client's Databricks workspace: plan PF0-PF9 in
  `docs/spec-performance.md` (measure first; X-17 formatting merges before any PF branch).
- **Performance, second round (P0):** X-113 (logging) first, then X-108 and X-111, X-110, X-107, X-109 (Lead); PF8 can
  start (TL). Findings: the log entry of X-107 to X-113.
- **Performance, third round (P0):** part B of `docs/spec-performance.md`: X-141 and PF10 can start, then the harness (PF11) and the *before*
  report from the client's workspace (PF9); PF12 after PF8. Listing pages read Postgres only (ADR-063).
- **Planned (Lead):** the repository moves to a private GitLab project, GL1 to GL10: `docs/spec-gitlab-move.md`. The team goes on here until
  switch day (GL7).
- **Lakebase:** X-103 and X-104 are merged; still to be confirmed on the client's workspace.
- **Next (P0, Lead):** nobody waits: long actions as jobs on PgQueuer, a worker service and three modules
  (`docs/spec-async-jobs.md`, Q0-Q14; Q0 spike first).
- **Next for the TL and SDE3 (P1):** model management, MM1-MM14:
  `docs/spec-model-management.md`, order in `docs/plan-model-management.md`. Part C (compare and recommend models, MM15 to MM24)
  is planned; MM16 can start, MM15 after X-124.
- **Planned (P1):** sign-in with a default System account, SSO and password, SI1-SI5: `docs/spec-sign-in.md`,
  order in `docs/plan-sign-in.md`. The Databricks profiles have access control off until SI5.
- **Planned (P1), DevOps and DevOpsTL:** the AI gateway controlled from Nebula (AG8 to AG23): `docs/spec-ai-gateway.md`, order in
  `docs/plan-ai-gateway.md`; built against Kong's Admin API, Konnect only if a deployment uses it. AG8, AG9, AG10 and AG22 can start.
- **Open work:** see `board.md` (`python3 scripts/ledger.py status`).

## Open actions (outside the board)

| # | Action | Owner | Notes |
|---|---|---|---|
| A3 | Check that the published prompt version from the seed pack (`@champion`) answers on the client's workspace | Lead | Locally the seed pack publishes v4; until a version is published the agent fails closed |
| A4 | Target `ci`: schema `workspace.lighthouse` belongs to SP `lighthouse-ci`; the first `ci` approval needs a grant or an SP-run promote | Lead | Parked while Databricks is for demos only |
| A5 | Real-model job run on dev (`lighthouse_prompt_eval` with judges) for READY evidence from real models | Lead | Parked; needs the Lead's OK |
| A6 | Verify SP `lighthouse-ci` can call the model serving endpoints (real-model CI runs) | Lead | Parked; mock CI works |
| A7 | Rotate the `lighthouse-ci` OAuth secret before **2027-02-23** | Lead | Commands in `docs/databricks-setup.md` step 7 |
| A9 | Agree the rubric/judge weights (0.6/0.4) and the 0.8 threshold with a claims SME (ADR-008) | Lead | Per spec in `config/evals/` |
| A12 | Clean-up of old local MLflow prompts and experiments made by tests (list in `archive/state-2026-12-20.md`) | Lead | Ask first; local only |
| A13 | Optional: rotate the local `KONG_API_KEY` | Lead | Local-only key |
| A14 | Optional: Docker Desktop memory 4 GB (2 GB caused an MLflow out-of-memory error) | each developer | |
| A15 | Client workspace: confirm prerequisites and permissions with the client admin (runbook sections 1-3; notebook 00 step 0b prints the requests) | Lead | Replaces S3 and E1 |
| A16 | Client workspace: deploy per `docs/deployment-runbook.md` and fill in its *Check the deployment* table | Lead + all | Record the deployment KPIs in `docs/metrics.md` |
| A17 | First real run of `notebooks/00_workspace_setup` on the client's workspace | Lead + all | Fix and re-zip if a step fails |

Closed on 2026-12-20 (X-60): A1 (demo of 2026-11-30 held), A2 (#3 merged), A8 (AC8, `access/sod.py`),
A10 (moved to `roadmap.md`), A11 (superseded by X-20: use cases visible in MLflow).

## Standing facts

- The repository is **public**: no people's names, e-mails, workspace hosts or IDs in git; owners are roles.
- **After every pull:** `python3 scripts/setup_local.py` (stack, migrations to head, sign-in data, UI build).
- **Local stack:** Kong (proxy :8100, Admin :8101), MLflow :5000, Ollama models, Keycloak (`local-oidc`), Postgres
  `lighthouse` on :5434 (`local-postgres`); `setup_local.py --check` reports what is missing.
- **CI:** `test` (full pytest with Postgres, ruff, UI) and `pr-ready` on every pull request into `dev`;
  deploy on push to `main` stays off.
- **Known limits on Databricks Free Edition:** daily compute limit blocks every query until it lifts; probe the
  warehouse with one `SELECT 1` before planning warehouse work.
