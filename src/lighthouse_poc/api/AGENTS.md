# Module: api (`src/lighthouse_poc/api`)

The HTTP API (FastAPI) the web client and other callers use. It checks who is asking and what they may do, validates
input, calls core and returns catalogued notices on failure. Business logic belongs in core.

The project rules in the rules file at the repository root apply here in full. Particular to this module:

- **One file per area.** A route goes into its area's `*_routes.py` (`create_app` only composes); the logic behind it
  into the area's `*_service.py`, a part of `AppServices` that reaches shared things through `self.app`. Helpers that
  several route files need are in `route_helpers.py`. A feature of its own gets `<feature>.py` with an
  `install_<feature>` function that adds its routes. `services.py` wires the parts together and `app.py` installs the
  routes: neither gets new feature code. SQL warehouse reads and writes are in `warehouse.py`.
- **Saved records belong to an organization.** Whatever reads a dataset's records for a request takes `owns` as a
  required keyword argument (no default) and the route passes `dataset_owner(request)`; test it through the route with
  another organization's dataset, not only through the service.
- **Never block the event loop or hold a thread while waiting.** In an `async` path a blocking call goes through
  `run_in_threadpool`; a stream (chat reply, job updates) waits asynchronously, so open tabs do not use up threads.
- **Cached reads.** Writes go through `AppServices.platform_sql` (or `access_sql`) so that only the caches they affect
  are dropped, and several statements that are one change through `services.execute_all`; a new table is listed with its domain in `query_cache.py`. A change a person makes shows at once:
  invalidate the cache that holds it.
- **Imports core, never the other way round** (import contract `core-never-imports-api`). When core needs something
  that lives here, move it to core and re-export the old name here.
- **Every route** is declared in `permissions.py` `ROUTES` (permission and, for prompt, dataset and use-case paths, the
  resource kind); failures reach people only through the rules in `errors.py`; lists filter by scope before paging.
- **The OpenAPI schema is the contract with the web client.** After changing a route, its path or a request model:
  `python3 scripts/export_openapi.py`, then `npm run api:types` in `apps/lighthouse_demo/web`, and commit both
  `openapi.json` and `src/generated/openapi.ts`. `tests/test_module_boundaries.py` fails on a stale schema and on a
  path the web calls that no longer exists.
- Long work (about a second or more) is a background job: the route answers `202` with the job ID.

Checks for a change here: `ruff check .`, `lint-imports`, `pytest`; the web checks when the schema changed.
