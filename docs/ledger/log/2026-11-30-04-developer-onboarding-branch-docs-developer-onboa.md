# 2026-11-30 (developer onboarding; branch `docs/developer-onboarding`)

- `docs/developer-onboarding.md`: laptop setup for macOS and Windows (WSL2 recommended, PowerShell
  equivalents) in three tracks (A local core, B demo app locally on `local-postgres`, C Databricks
  dev), each with verification steps; everyday commands; troubleshooting. Linked from README,
  `docs/local-development.md`, the app README.
- `run_local.sh --local`: the demo app without Databricks (local-postgres profile, loads `.env`,
  SQLite sessions); `LIGHTHOUSE_APP_PORT`. Verified: UI, Playground through Kong/Ollama recorded in
  Postgres, Dashboard. Every Track A check command was run on this laptop.
- Consistency: install `.[dev,platform,app]` everywhere, Node 20+ in prerequisites, `.env.example`
  (local-postgres, `LIGHTHOUSE_PLATFORM_DB_URL`), `.gitattributes` (`*.sh` LF for Windows clones),
  KPI "Developer onboarding time". Windows steps written from the documented tools, not yet run on a
  Windows laptop: the first Windows developer confirms or fixes them.
