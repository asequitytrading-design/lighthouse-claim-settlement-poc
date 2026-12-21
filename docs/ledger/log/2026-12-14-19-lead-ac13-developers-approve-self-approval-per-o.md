# 2026-12-14 (Lead: AC13 developers approve, self-approval per organization)

- Developers approve, reject and publish; `organization.self_approval` (revision 0011, ADR-029):
  `allowed` by default (decision recorded as self-approved: approval record, version tag, badge on Review
  & Publish), `blocked` keeps ADR-028 rule 2. The engine reads it from the resource, the API and
  `lighthouse promote` from the store. Org admins and superadmins set it on *Access & roles → Settings*
  (`POST /api/access/orgs/{org_id}/settings`, audited); the Organizations page shows it. The review queue
  marks `can_decide` and `yours`; people who may approve see *Waiting for your review* first on Home and
  a count on Review & Publish. Viewer stays read-only (test). ADR-029, CLAUDE.md, spec, runbooks,
  notebooks 00/02, metrics, both demo scripts and the architecture ER updated.
- Tested: `pytest` (864 passed), `tests/test_postgres_platform.py` on local Postgres (14), `npm run
  build`, browser click-through in enforce mode (developer, reviewer, admin see their queue first and
  the count; viewer does not; admin changes the setting; no console errors). Local `lighthouse` database
  upgraded to 0011. Not tested: Databricks (AC12).
