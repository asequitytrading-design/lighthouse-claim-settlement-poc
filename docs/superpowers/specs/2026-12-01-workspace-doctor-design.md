# Workspace doctor: design

Status: draft for approval, 2026-12-01. Implements Track C of `docs/spec-workspace-v2.md`
(C1 `config/workspace.yaml`, C2 `lighthouse platform doctor`). Synthetic data only.

## Intent and why

Today the work runs on a personal Databricks workspace. Later the same code moves to the client's
workspace, where many permissions and features will be missing: no new catalog, possibly no Vector
Search, Genie, managed MCP, Lakebase or `system.ai` models. The first client run (zip v2,
2026-11-30) was slow because workspace and model names were found and fixed by hand in several
files and gaps were met one failed step at a time.

The doctor gives the developer, in one run, a report of **what access they have, what they do not
have, what differs from the config, and exactly what to ask the client's administrator for**,
without changing anything.

## Goals

1. One command, `lighthouse platform doctor`, runnable against any workspace (personal or client)
   and from notebook 00 step 0a. Read-only; creates and edits nothing tracked.
2. Every check runs even when others fail. One run yields the full picture.
3. One combined report with three outputs: the terminal table, `doctor-report.md` (includes a
   "what to ask your administrator" section that can be forwarded), and
   `config/workspace.suggested.yaml` (values found in the workspace).
4. **Existing-catalog mode** (the only mode): the catalog is given, never created. Missing rights
   are reported as grants on that catalog (`USE CATALOG`, `CREATE SCHEMA`), never as "create a
   catalog". The setup still creates its schemas inside it.
5. Code scan: workspace-specific literals outside `config/workspace.yaml`, reported with file:line
   and the key to move them to.
6. Environment scan: `config/workspace.yaml` against the workspace (host, app name, Lakebase
   project/database, experiment path writable, secret scope and key, gateway reachable, each
   logical model's route listed, no paid call).
7. A manual-run guide for the client workspace, printed at the end of the report and added to
   `docs/deployment-runbook.md`.

## Non-goals and anti-goals

- No single-schema mode (decided: schemas can be created, catalogs cannot).
- The doctor never fixes, creates or edits anything; the developer applies the replacements.
- No paid model calls, no data written to the workspace.
- Failure modes: a doctor that crashes on the first missing permission; a report containing
  secrets, tokens, full e-mail addresses or workspace identifiers; a report that says OK where a
  check could not run (use UNKNOWN with the reason).

## Constraints

- Repo rules (`CLAUDE.md`): OOP/SOLID with injected dependencies; reusable logic in
  `src/lighthouse_poc`; vendor calls only through a port, dialect/vendor code in one module
  (`docs/portability.md`, coupling map version bumped in the same commit); typed exceptions and
  structured logging; failures shown to people as catalogued notices (ADR-023); no real client data;
  the repository is public, so shipped config holds placeholders only; KPIs added to
  `docs/metrics.md`; D-7 recorded as an ADR (ADR-025 onward) when C1 merges.
- The Databricks bundle cannot read arbitrary YAML; C1 needs a generator for bundle variables
  (today `variable-overrides.json`).
- C1 is planned after B1 (Kong on every profile). The code scanner does not depend on it.

## Approaches considered

- **A. Extend `access-check` in place.** Smallest change, but mixes two jobs in one class and
  leaves its hard-coded defaults (`lighthouse-vs`, `lighthouse-demo`) tangled. Not chosen.
- **B. New `doctor` composing two parts (chosen, by the developer).** The existing `AccessChecker`
  stays as the access half; a new config scanner is the other half; a `DoctorReport` combines
  them. Matches the spec's C1 then C2 and each half is testable with a fake SDK.
- **C. Notebook only.** Not testable offline, cannot run before a workspace exists. Rejected.

## Design (approach B)

New module `src/lighthouse_poc/platform/doctor.py` (name is the builder's to settle):

- `DoctorFinding(item, file, line, value_in_file, found_in_workspace, replace_with, status, ask)`;
  status `OK | MISSING | UNKNOWN` as in `access_check.py`.
- `WorkspaceConfig` loader for `config/workspace.yaml` (C1): typed, validated, raises a typed
  configuration error. Placeholder values only in the repository.
- `CodeScanner`: walks tracked files with a pattern list (workspace hosts, workspace/space IDs,
  e-mail addresses, `system.ai.*`, catalog names); allow-lists `config/workspace.yaml`, docs and
  tests; names the target key for each hit.
- `WorkspaceProbe` port wrapping the Databricks SDK (real implementation and an in-memory fake).
  Environment checks are small classes behind a common `Check` protocol; a check that raises is
  logged (error type only) and reported UNKNOWN, as `AccessChecker.run()` does.
- `AccessChecker` is reused unchanged except: catalog-missing text asks for grants, not creation;
  its defaults come from `WorkspaceConfig`.
- `DoctorReport`: `render()` for the terminal, `write_markdown()`, `write_suggested()`. Report
  contents follow the data rules: user shown as `name@…`, no tokens, no workspace identifiers
  except the host the developer supplied.
- CLI `lighthouse platform doctor` (flags like `access-check`: `--profile`, `--catalog`,
  `--prefix`, `--warehouse`, `--app-name`, plus `--out-dir`); exit code 1 when anything is MISSING
  or a config difference remains. Notebook 00 step 0a is a thin cell calling the module and
  stopping while a difference remains.

## Running it manually on the client workspace (goes into the report and the runbook)

1. Install Python 3.12 and the Databricks CLI; unzip the hand-over; `pip install -e ".[platform,app]"`.
2. `databricks auth login --host <client-workspace-url> --profile <name>` (the profile is chosen by
   the developer, never auto-selected).
3. Fill `config/workspace.yaml` with the client's values.
4. `lighthouse --profile databricks platform doctor --catalog <existing catalog> --prefix <prefix>
   --warehouse <warehouse id>`.
5. Read `doctor-report.md`; send its "ask your administrator" section; replace the values in
   `config/workspace.suggested.yaml`; rerun until nothing is MISSING.

## Decided in conversation

- Schemas can be created in the existing catalog; catalogs cannot be created.
- Approach B.

## My calls (change any)

- Report is a markdown file plus terminal table plus suggested YAML.
- Exit code 1 on MISSING or remaining config difference.
- `config/workspace.yaml` holds literal values (no `${VAR}` substitution) so the doctor can report
  the exact value and line.
- Delivery in three pull requests into `dev`: (1) C1 file, loader and consumers; (2) code scanner
  and report, offline; (3) environment probes, CLI command, notebook step.

## Answered by the existing spec (added after the builder check)

- **`config/workspace.yaml` keys (C1, D-7 in `docs/spec-workspace-v2.md`):** workspace host, app
  name, Lakebase project/branch/database, experiment path, secret scope and key names, gateway
  base URL, logical model to gateway route map, and the active implementation per service.
  `docs/spec-workspace-v2.md` Track C is the authority for this list.
- **Relation to profiles:** the spec says profiles, the model catalog and the bundle read from the
  workspace file. Profiles keep the environment kind (local vs databricks) and read per-workspace
  values from `workspace.yaml`, replacing today's `${VAR:-default}` workspace values. The workspace
  file wins where they disagree. This updates ADR-001's wording ("environment differences live only
  in profiles") and is recorded in the new ADR.

## More calls made after the builder check (change any)

- **Order:** PR 1 (C1) is not blocked by B1 for every key; only the gateway entry waits for B1. The
  code scanner (PR 2) needs no workspace file, only its pattern list. If `workspace.yaml` is absent,
  the doctor reports one MISSING finding for it and still runs every other check.
- **Scanner scope:** scans `src/`, `config/`, `notebooks/`, `scripts/`, `web/src/` and
  `databricks.yml`. Excludes `docs/`, `tests/`, Alembic revisions, `seed/`, and
  `config/workspace.yaml` itself. A short allow-list file lists legitimate non-hits. Hits for hosts,
  workspace/space IDs and e-mail addresses fail the exit code; hits for catalog and `system.ai.*`
  names are reported as "move to key" but do not fail it until C1's consumers are migrated.
- **"Config difference":** a value in `workspace.yaml` that differs from what the workspace reports,
  or a value still equal to its shipped placeholder. UNKNOWN does not block, but is listed with its
  reason in the report.
- **Environment checks:** access half reuses `AccessChecker` (Vector Search, Genie, managed MCP,
  Apps, Lakebase, experiment folder, warehouse, models). The new probe adds host, app name,
  secret scope/key (existence only, never the value), gateway reachability and route listing. If a
  gateway has no free route listing, that check reports UNKNOWN with the reason instead of making a
  paid call.
- **Where output goes:** the default `--out-dir` is `./doctor-out/`, added to `.gitignore`.
  The report can contain workspace values found by the scan (app, warehouse, project names), so it is
  never committed and is not part of the hand-over zip. The terminal output prints the same, minus
  nothing secret.
- **Profiles:** `lighthouse --profile` selects the config profile. The Databricks auth profile
  comes from `--databricks-profile` (or `DATABRICKS_CONFIG_PROFILE`), never auto-selected; in a
  notebook the notebook identity is used, as `access-check` does today through `WorkspaceClient()`.
- ADR-023 notices apply to the UI; for this CLI the equivalent is a typed error with a short
  message and a log reference. KPIs added to `docs/metrics.md`: manual fixes during setup,
  checks MISSING per run, setup time to first answer.

## Left to the builder

Module and class names; the exact regex list; how the bundle-variable generator is wired; the
test fakes; the wording of the administrator requests (reuse `access_check.py` wording where it
exists); the ADR number.
