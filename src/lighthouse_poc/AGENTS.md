# Module: core (`src/lighthouse_poc`, everything except `api/`)

The platform's domain and its adapters: configuration and profiles, prompts and the prompt service, evaluation and
scorers, access control, agents and their tools, the platform store with its migrations, the operational store for
background jobs, usage tracking. The API is one consumer of core; the worker (`src/lighthouse_worker`, background jobs) is another.

The project rules in the rules file at the repository root apply here in full. Particular to this module:

- **Never import the API.** Nothing in core imports `lighthouse_poc.api`, directly or through another module (import
  contract `core-never-imports-api` in `pyproject.toml`, checked by `lint-imports` and
  `tests/test_module_boundaries.py`). Logic the API and something else both need lives here; the API keeps its old
  name as a re-export (for example `prompt_service.PromptRegistryService`, `dataset_records.dataset_record`).
- **Never import the CLI** (import contract `library-never-imports-cli`): it is one consumer of core.
- **Between classes, public methods only:** no reaching into another object's `_` members.
- **A larger feature is its own folder** (for example `platform/model_register/`).
- **One place for each:** reading and writing the CSV files people upload or download is `csv_file.py` (the dataset
  upload and template still do their own); how a spec's records become model calls is `eval_adapters.py`; settings
  changed in the app are read through `platform/live.py`; database differences are in `platform/dialect.py`.
- **Many rows are written in one step**, never one statement per row. On a warehouse without transactions the new rows
  are written not yet current and the last statement switches them on.
- **A new package** (a folder or a top-level module) goes into that contract's `source_modules` in the same change;
  the test fails until it is there.
- **Vendor services only through ports**, with dialect SQL in one module per port; platform SQL changes are tested
  against local Postgres (`tests/test_postgres_platform.py`); the operational store has its own Postgres-only
  migrations in `platform/alembic_ops/`.
- **The access store has ports** (`access/ports.py`): a new public method of `AccessStore` goes into one port and into
  `MemoryAccessStore` in the same change, with a case in `tests/test_access_store_contract.py`; the test fails until it does.
- **One place per rule.** What may be approved is decided in `release.py`, what may be retired in `retirement.py`,
  for the app and the CLI alike; a new rule goes there, never into a route or a command.
- **Agents.** A new agent is a registry entry; a new kind of agent adds one `register` call in `agents/runtimes.py` and
  its own folder. `agents/core` and `agents/tools` name no use case: an agent's wording and its rules on what it must
  not decide live in its own folder (for example `claims_copilot/policy.py`), with tests of sentences that must be
  removed and factual ones that must stay.
- Typed exceptions with the cause kept; structured logs without prompt or response text, health details or secrets.

Checks for a change here: `ruff check .`, `ruff format --check .`, `lint-imports`, `pytest` (with the Postgres tests).
