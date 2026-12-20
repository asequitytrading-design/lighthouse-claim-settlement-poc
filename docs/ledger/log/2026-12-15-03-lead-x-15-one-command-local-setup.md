# 2026-12-15 (Lead: X-15 one-command local setup)

- `python3 scripts/setup_local.py`: the one command after every pull (and on a new laptop). It installs
  `.venv` when `pyproject.toml` changed (uv when present), writes `.env` with generated local secrets (never
  replaces a value, never prints one; `KONG_PG_PASSWORD` left to its compose default), starts the compose
  stack and seeds Kong, creates the `lighthouse` database, migrates to head, syncs the model catalog, writes
  the sign-in organizations and group mappings (the app's own `ensure_directory`), registers the starter
  prompt only when none exists and builds the UI; then a readiness check (`--check` runs only that).
  `demo-pg` creates the `lighthouse` database on a new volume (`docker/demo-pg/`); `run_local.sh` rebuilds a
  stale UI. Postgres "relation/column does not exist" now shows *Part of the platform is not set up yet*
  (was *Conversation storage is not available*); the app logs `platform_schema_behind` at start on local
  Postgres. The log formatter keeps `reason` (it was dropped, also for `platform_records_skipped`).
  Sign-in data stays out of the migrations on purpose: revision 0010 creates the AgenticPlatform
  organization everywhere; the personas' organizations and group mappings are local-only and must never
  reach a client or Databricks database. Script, `docker/` and its test stay out of the client zip.
- Tested: `pytest` (877 passed), `tests/test_postgres_platform.py` (14), hand-over tests (42); a developer's
  case on a scratch prefix: schemas at 0009 → app start logs `platform_schema_behind`, sign-in shows the
  corrected notice → setup command → 0011, every persona signs in under enforce with its role; full setup on
  the Lead's laptop: `Ready` in 19 s; a new `demo-pg` volume creates `lighthouse` (throwaway container).
  Not tested: a brand-new laptop end to end (no second machine), Windows/PowerShell, Databricks (not touched).
