# 2026-12-14 (Lead: AC11 access-control docs; AC series AC1-AC11 complete locally)

- AC11: CLAUDE.md access-control rule (declare every route in `api/permissions.py`, org claim and
  scoping, separation of duties, CSRF, no e-mails/tokens in logs) and the admin-error-details rule;
  client runbook *Sign-in and access control* (identity choice, Entra ID app registration, groups claim
  and overage, ALB OIDC on ECS/EKS, bootstrap superadmin, audit → enforce); architecture pages: access
  tables shown as built, "identity flow" moved from *Still to agree* to agreed; R4 → done.
- Hand-over to SDE3: AC1-AC11 are merged on `dev` and tested locally only (offline suite, local
  Postgres, Keycloak e2e, enforce smoke). Open: AC12 (one Databricks App test of the whole package,
  Lead's OK needed). Known limits: error details are per app instance; Databricks Apps sign-in,
  Lakebase session ownership and Unity Gateway `lh_org` tags untested on a workspace.
