---
applyTo: "src/lighthouse_poc/api/**"
---
These files belong to the **api** module. Follow `src/lighthouse_poc/api/AGENTS.md` and the rules file at the
repository root. Above all: every route in `permissions.py` `ROUTES`; failures only as catalogued notices
(`errors.py`); business logic in core; after a route or request model changes, run `python3 scripts/export_openapi.py`
and `npm run api:types` in `apps/lighthouse_demo/web`, and commit `apps/lighthouse_demo/web/openapi.json` and `apps/lighthouse_demo/web/src/generated/openapi.ts`.
