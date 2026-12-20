# 2026-12-14 (Lead: AC3 sign-in)

- AC3 built locally (no Databricks): identity providers (`dev` personas, `databricks_apps`,
  `oidc_header` with ALB ES256 JWT verification), sign-in service (JIT principal on issuer + subject,
  group sync from `idp_group_mapping`, bootstrap superadmin from `LIGHTHOUSE_BOOTSTRAP_SUPERADMINS`,
  hashed server-side sessions with 8 h / 1 h idle limits), `/auth/*`, `/api/me`, `/api/me/org`,
  CSRF double submit, seven catalogued notices. Profile `local-postgres` signs in with dev personas
  in `audit` mode. Coupling map 1.8.0. Tested: offline suite, sign-in round trip on local Postgres.
  Not tested: Databricks Apps headers on a real workspace (AC12).
