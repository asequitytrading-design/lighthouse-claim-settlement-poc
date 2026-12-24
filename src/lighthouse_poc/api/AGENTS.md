# Module: api (`src/lighthouse_poc/api`)

The HTTP API (FastAPI) the web client and other callers use. It checks who is asking and what they may do, validates
input, calls core and returns catalogued notices on failure. Business logic belongs in core.

The project rules in the rules file at the repository root apply here in full. Particular to this module:

- **One file per area.** A route goes into its area's `*_routes.py` (`create_app` only composes); the logic behind it
  into the area's `*_service.py`, a part of `AppServices` that reaches shared things through `self.app`. Helpers that
  several route files need are in `route_helpers.py`.
- **Imports core, never the other way round** (import contract `core-never-imports-api`). When core needs something
  that lives here, move it to core and re-export the old name here.
- **Every route** is declared in `permissions.py` `ROUTES` (permission and, for prompt, dataset and use-case paths, the
  resource kind); failures reach people only through the rules in `errors.py`; lists filter by scope before paging.
- **The OpenAPI schema is the contract with the web client.** After changing a route, its path or a request model:
  `python3 scripts/export_openapi.py`, then `npm run api:types` in `apps/lighthouse_demo/web`, and commit both
  `openapi.json` and `src/generated/openapi.ts`. `tests/test_module_boundaries.py` fails on a stale schema and on a
  path the web calls that no longer exists.
- Long work (about a second or more) becomes a background job once the jobs module exists: the route answers `202`
  with the job ID.

Checks for a change here: `ruff check .`, `lint-imports`, `pytest`; the web checks when the schema changed.
