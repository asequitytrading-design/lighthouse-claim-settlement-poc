---
applyTo: "src/lighthouse_worker/**/*.py"
---
These files belong to the **worker** module. Follow `src/lighthouse_worker/AGENTS.md` and the rules file at the
repository root. Above all: the worker never imports `lighthouse_poc.api` or the CLI (checked by `lint-imports`) and
meets the API only through `lighthouse_poc.jobs`; every job goes through `JobRunner`; handlers are idempotent; logs
and progress lines never carry payload, prompt or response text; the event loop is never blocked.
