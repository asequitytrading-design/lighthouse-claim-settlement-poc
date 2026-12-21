# 2026-12-14 (AC2 in review #43, Lead)

- AC2: Alembic `0010_access_control` (8 tables; `org_id` on 8 tables; AgenticPlatform org and
  backfill; prompts/datasets as org resources), `platform/access_queries.py`, `access/store.py`
  (BindingSource + AuditSink), `access/admin.py` (grant/revoke/disable/orgs through the fixed rules,
  first-superadmin bootstrap), seed pack (orgs, group mappings, resources; never people), coupling
  map 1.7.0. Local Postgres at head 0010 (tests); Databricks not migrated (AC12).
