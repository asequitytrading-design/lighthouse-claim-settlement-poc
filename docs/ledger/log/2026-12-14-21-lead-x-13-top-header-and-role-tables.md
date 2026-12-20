# 2026-12-14 (Lead: X-13 top header and role tables)

- Fixed top header across the app: sidebar toggle, Lighthouse logo and caption top left, the account
  menu (person, roles, organization switch, sign out) top right, opening downwards; logo and account
  menu removed from the left panel. Access & roles: the role list became two tables, *Roles* (role,
  applies to, who it is for) and *What each role can do* (actions × roles: ✓, "own and shared", –), drawn
  from `GET /api/access/roles`, which now returns each role's permissions. Demo script, spec and runbook
  wording updated. Tested: `pytest`, `npm run build`, browser screenshots (expanded and collapsed panel,
  menu open, role tables) with no console errors. Not tested: Databricks (AC12).
