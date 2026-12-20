# 2026-12-01 (Track A released to `main`; Databricks on hold)

- #22 (A6 + Overview blank-page fix) merged into `dev`; #23 `dev` → `main` opened and merged with the
  Lead's admin bypass (`ccc810d`, merge commit so `main` and `dev` share history). Checks `test` and
  "PR into main comes from dev" passed; the deploy job was skipped (`DEPLOY_ON_MAIN` not set), so
  nothing reached the workspace. Track A has not run against the Databricks profile yet.
- Track C (setup doctor, `config/workspace.yaml`) picked up by the SDE3.
- Until the user says otherwise: no Databricks launches; ask before starting Lakebase or the app.
- Team workflow rules in CLAUDE.md, the Work board, client zip allow-list (nothing internal ships; the new
  scan found a developer temp path in `seed/demo/runs.json`, rewritten in the zip, fix at the next seed
  export), branch auto-delete, squash-only `dev`, rollback by revert pull request (#24).
  Work continues locally (workflow, use cases, visuals) on the `local-postgres` stack.
