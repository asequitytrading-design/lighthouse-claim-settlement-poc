# 2026-12-14 (Lead: AC6 access UI)

- AC6 built locally: sign-in page (test persons; single sign-on button for `oidc`), account menu with
  organization switcher and sign out, CSRF header on every change, buttons hidden by permission,
  *Access & roles* (members, identity-provider groups, audit) and *Organizations* pages over
  `/api/access/*` (feature `access`), demo scripts updated. Fixed: enforce mode refused the built UI's
  `/assets` (undeclared static mount), so the sign-in page was blank. Tested: offline, `npm run build`,
  enforce smoke on local Postgres (sign-in, members, grant/revoke, mappings, audit, CSRF refusal,
  developer refused), sign-in page in headless Chrome. Not tested: signed-in pages clicked through in a
  browser; Databricks (AC12). Local `lighthouse` database upgraded to 0010.
