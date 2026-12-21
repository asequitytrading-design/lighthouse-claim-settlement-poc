# 2026-11-30 (R13 step 6: Postgres as the second target; branch `feat/r13-step6-dialect-migrations`)

- One revision chain for every dialect: revisions stay Databricks SQL (authoring dialect, run as
  written; checksum of 0001-0008 pinned by a test), `SqlDialect.ddl()` translates for Postgres,
  `per_dialect(...)` for what does not translate (0001/0004 gateway system table, 0005 MERGE + UC
  function → Postgres function). Postgres: one transaction per revision, dependent views restored
  when a view's columns change, restore points SKIPPED.
- Writers per dialect (model catalog, rate card, app settings, usage events; Databricks SQL
  byte-identical), `dialect.round` (found by the real-database test: Postgres has no
  round(double, n)), Postgres engine from `platform.database_url` (autocommit), profile `extends:`
  and `config/profiles/local-postgres.yaml`; usage recording no longer requires Unity Gateway.
- Verified on local Postgres only (demo-pg container, database `lighthouse`; no Databricks calls):
  CLI `db upgrade` / round trip / `models sync` (idempotent), `tests/test_postgres_platform.py` (6),
  demo app on `local-postgres`: runs page, dashboard and rate card from Postgres, a Playground call
  recorded and read back through the cost views. 414 offline tests (+6 Postgres, skipped in CI).
- Known gap: dataset/use-case pages need a UC prompt name (clear message on OSS MLflow): DatasetStore
  on OSS MLflow is a follow-up. Docs: portability map 1.2.0 (dialect rules, Databricks → AWS service
  pointers dated 2026-11, lift-and-shift tooling plan = R15), ADR-021 addendum, 3 KPIs, CLAUDE.md,
  `docs/local-development.md`.
- PR #12 CI fixes: a test needed the optional `psycopg` driver (now skipped without it); live
  app settings were not applied on a machine up for less than 60 s (monotonic clock vs a last-read
  time of 0; CI runners): "never read" is now explicit. Merged with the user's OK.
