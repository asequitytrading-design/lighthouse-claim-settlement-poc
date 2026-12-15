# Workspace doctor (Track C) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** One read-only command, `lighthouse platform doctor`, that reports on any Databricks workspace what access the developer has, what they lack, what differs from `config/workspace.yaml`, and what to ask the client administrator for.

**Architecture:** `config/workspace.yaml` (C1) becomes the single home of per-workspace values. A new package `src/lighthouse_poc/platform/doctor/` holds a code scanner, environment checks behind a `WorkspaceProbe` port (the only module touching the Databricks SDK), and a report builder. The existing `AccessChecker` is reused as the access half. CLI command and notebook 00 step 0a are thin callers.

**Tech Stack:** Python 3.12, argparse CLI (`cli.py`), PyYAML, Databricks SDK (`WorkspaceClient`), pytest with fakes (no network).

**Spec:** `docs/superpowers/specs/2026-12-01-workspace-doctor-design.md` (also `docs/spec-workspace-v2.md`, Track C and D-7). Executors read both. If `docs/superpowers/plans/` is wanted in git, copy this file to `docs/superpowers/plans/2026-12-01-workspace-doctor.md` as the first action after plan approval (plan mode only allows this file now).

## Global Constraints

- Delivery: three pull requests **into `dev`**, each from `dev` (`git switch dev && git pull && git switch -c feat/<item>-<slug>`): `feat/c1-workspace-config`, `feat/c2a-doctor-scan-report`, `feat/c2b-doctor-probes-cli`. The `test` check must pass; a teammate looks before merge. Commit trailer: `Co-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>`.
- OOP/SOLID, constructor-injected dependencies; reusable logic in `src/lighthouse_poc`; vendor (Databricks SDK) calls only in `platform/doctor/probe.py` and `platform/access_check.py` (`docs/portability.md`); typed exceptions from `lighthouse_poc/exceptions.py` (`ConfigurationError`), structured logging, never swallow errors, never report OK for a check that could not run (UNKNOWN + reason).
- Read-only: the doctor never creates or edits tracked files or workspace objects; no paid model call; a secret's value is never read into a report or log (existence only).
- Report data rules: user shown as `name@…`; no tokens/secrets; output only under `./doctor-out/` (gitignored, excluded from the hand-over zip).
- Existing-catalog mode only: a missing catalog is a grant/name request ("name an existing catalog; `GRANT USE CATALOG, CREATE SCHEMA`"), never "create catalog".
- Shipped `config/workspace.yaml` holds placeholders only (public repo); literal values, no `${VAR}` substitution inside it.
- Exit code 1 when anything is MISSING or a config difference remains; UNKNOWN lists its reason but does not block. Code-scan hits for hosts, workspace/space IDs and e-mail addresses fail the exit code; catalog and `system.ai.*` hits are advisory until consumers are migrated.
- Docs in the same change: `docs/metrics.md` KPIs (name, definition, unit, collection point, target, owner), `docs/portability.md` coupling map + version bump (1.3.0 -> 1.4.0, changelog row), `docs/deployment-runbook.md`, notebook 00 step 0a, ADR-025 in `docs/decisions.md` (updates ADR-001 wording), a line in `CLAUDE.md` guide.
- Client machine is Windows 11: use `pathlib`, write files with `encoding="utf-8"`, no shell-specific assumptions.

## Review Focus

1. `workspace.yaml` missing, empty or malformed -> one MISSING finding with the reason; every other check still runs (tests: Task 9).
2. A probe call raises `PermissionDenied`/`NotFound`/network error -> that item is MISSING or UNKNOWN with an ask, never a crash or a false OK (Task 9).
3. Secret scope present but key absent, and key present: report says so without ever reading the value (Task 8, 9).
4. Values still equal to shipped placeholders are a difference even when the workspace is unreachable (Task 9).
5. Catalog not visible or lacking `CREATE SCHEMA` -> request text never says "create catalog" (Task 10).
6. Reports and suggested YAML land only in `doctor-out/`; zip build excludes it; Windows path and UTF-8 output work (Task 7, 12).

---

## PR 1: C1 `config/workspace.yaml`

### Task 1: WorkspaceConfig loader and placeholder file

**Files:**
- Create: `config/workspace.yaml`, `src/lighthouse_poc/platform/workspace_config.py`
- Test: `tests/test_workspace_config.py`

**Interfaces:**
- Produces: `@dataclass(frozen=True) class WorkspaceConfig` with fields `host: str`, `app_name: str`, `lakebase_project: str`, `lakebase_branch: str`, `lakebase_database: str`, `experiment: str`, `secret_scope: str`, `secret_key: str`, `gateway_base_url: str`, `model_routes: dict[str, str]` (logical name -> route), `services: dict[str, str]` (service -> active implementation, e.g. `vector_index: vector_search`); `WorkspaceConfig.is_placeholder(value: str) -> bool`; `WorkspaceConfig.field_lines: dict[str, int]` (key -> 1-based line in the file, for the report); `load_workspace_config(path: Path | None = None) -> WorkspaceConfig` (default `config/workspace.yaml`); `PLACEHOLDER_PREFIX = "<"` convention (`<workspace-host>`).
- Raises `ConfigurationError` (names the key) for missing file, bad YAML or a missing required key.

- [ ] **Step 1: Write failing tests** `test_loads_placeholder_file`, `test_missing_file_raises_configuration_error`, `test_missing_key_names_the_key`, `test_is_placeholder_true_for_angle_bracket_values`, `test_field_lines_point_at_the_yaml_line` (tmp_path files; assert line numbers).
- [ ] **Step 2: Run** `python -m pytest tests/test_workspace_config.py -v`; expect FAIL (module missing).
- [ ] **Step 3: Implement** loader in `workspace_config.py` (yaml safe-load, line numbers via `yaml.compose` marks) and write `config/workspace.yaml` with every key as a placeholder plus a header comment: "per-workspace values live only here; the doctor compares this file with the workspace".
- [ ] **Step 4: Run tests**; expect PASS.
- [ ] **Step 5: Commit** `feat(c1): workspace config file and loader`.

### Task 2: Profiles and model catalog read the workspace file

**Files:**
- Modify: `src/lighthouse_poc/config.py` (`_interpolate`/profile load), `config/profiles/databricks.yaml`, `src/lighthouse_poc/platform/model_catalog.py`, `config/model_catalog.yaml` (read the files first; keep local profiles working with no workspace file)
- Test: `tests/test_config_and_gateway.py` (extend), `tests/test_workspace_config.py`

**Interfaces:**
- Consumes: `load_workspace_config` (Task 1).
- Produces: profile token `${workspace:<key>}` resolved from the workspace file (placeholder or missing file -> `_Unresolved`, so the existing "fails only when needed" behaviour holds); `databricks.yaml` uses it for experiment, gateway base URL and model routes in place of the `${LIGHTHOUSE_*:-workspace-default}` values; model catalog `model_service` overridden by `WorkspaceConfig.model_routes[logical_key]` when present.

- [ ] **Step 1: Write failing tests** `test_workspace_token_resolves_from_file`, `test_placeholder_workspace_value_is_unresolved_not_error`, `test_local_profile_loads_without_workspace_file`, `test_model_catalog_uses_workspace_route_override`.
- [ ] **Step 2: Run** them; expect FAIL.
- [ ] **Step 3: Implement** token resolution in `config.py` and the catalog override; update `databricks.yaml` to use tokens (workspace file wins over env defaults; keep env vars only for per-run knobs like `LIGHTHOUSE_CATALOG`, which is the catalog the developer passes).
- [ ] **Step 4: Run** `python -m pytest tests -q`; expect all existing tests still PASS.
- [ ] **Step 5: Commit** `feat(c1): profiles and model catalog read workspace.yaml`.

### Task 3: Bundle variables generator, ADR-025 and docs for C1

**Files:**
- Modify: `src/lighthouse_poc/platform/workspace_config.py`, `src/lighthouse_poc/cli.py` (new `platform workspace bundle-vars` action), `databricks.yml` (descriptions point at the generator; defaults stay placeholders), `docs/decisions.md`, `docs/deployment-runbook.md` (replace the hand-written `variable-overrides.json` at line ~228 with the generated one), `CLAUDE.md`
- Test: `tests/test_workspace_config.py`, `tests/test_cli.py`

**Interfaces:**
- Produces: `bundle_variables(config: WorkspaceConfig, catalog: str, warehouse_id: str) -> dict[str, str]` (keys = `databricks.yml` variable names: `lakebase_instance`, `small_model_service`, `medium_model_service`, `judge_model_service`, `catalog`, ...); CLI `lighthouse platform workspace bundle-vars --catalog C --warehouse W [--out variable-overrides.json]` writes JSON with `encoding="utf-8"`.

- [ ] **Step 1: Write failing tests** `test_bundle_variables_maps_model_routes`, `test_bundle_vars_cli_writes_json`.
- [ ] **Step 2: Run**; expect FAIL.
- [ ] **Step 3: Implement** function and CLI action (register next to `access-check`, `cli.py:874`).
- [ ] **Step 4: Run** the tests; PASS.
- [ ] **Step 5: Write ADR-025** (D-7: one workspace file; profiles keep the environment kind and read values from it; amends ADR-001 wording) and the CLAUDE.md sentence "per-workspace values live only in `config/workspace.yaml`; `lighthouse platform doctor` checks it".
- [ ] **Step 6: Commit and open PR 1 into `dev`.**

---

## PR 2: C2a doctor, offline half (scanner and report)

### Task 4: Finding type

**Files:** Create `src/lighthouse_poc/platform/doctor/__init__.py`, `findings.py`; Test `tests/test_doctor_report.py`.

**Interfaces:**
- Produces: `@dataclass(frozen=True) class DoctorFinding(item: str, file: str, line: int | None, value_in_file: str, found_in_workspace: str, replace_with: str, status: str, ask: str = "")` with status in `OK|MISSING|UNKNOWN` (import constants from `platform/access_check.py`); `DoctorFinding.from_access(result: AccessResult) -> DoctorFinding`.

- [ ] **Step 1: Test** `test_from_access_keeps_status_and_ask`. **Step 2:** run, FAIL. **Step 3:** implement. **Step 4:** run, PASS. **Step 5:** commit.

### Task 5: CodeScanner

**Files:** Create `platform/doctor/code_scan.py`, `config/doctor_allowlist.yaml`; Test `tests/test_doctor_code_scan.py`.

**Interfaces:**
- Consumes: `DoctorFinding`.
- Produces: `class CodeScanner: __init__(self, root: Path, allowlist: Path | None = None, config_keys: Mapping[str, str] | None = None)`; `scan() -> list[DoctorFinding]`; each hit carries `file`, `line`, matched value, `replace_with="move to config/workspace.yaml key <key>"`; `blocking: bool` semantics via status MISSING (host, workspace/space ID, e-mail) vs UNKNOWN-with-"advisory" ask (catalog, `system.ai.*`).
- Scans `src/ config/ notebooks/ scripts/ web/src/ databricks.yml`; excludes `docs/ tests/ seed/`, Alembic revisions, `config/workspace.yaml`; honours the allow-list file.

- [ ] **Step 1: Write failing tests** `test_flags_databricks_host_literal` (`https://adb-123.4.azuredatabricks.net`), `test_flags_email_and_space_id`, `test_system_ai_name_is_advisory_not_blocking`, `test_excluded_dirs_and_workspace_yaml_not_scanned`, `test_allowlist_suppresses_hit`, `test_repo_has_no_blocking_hits` (runs on the real repo root; this pins C1's "done when").
- [ ] **Step 2: Run**; FAIL. **Step 3: Implement** regex table + file walker (UTF-8, skip binaries). **Step 4:** run; fix real repo hits by moving them or allow-listing with a reason. **Step 5: Commit.**

### Task 6: DoctorReport

**Files:** Create `platform/doctor/report.py`; Modify `.gitignore` (`doctor-out/`); Test `tests/test_doctor_report.py`.

**Interfaces:**
- Produces: `class DoctorReport(findings: list[DoctorFinding], user_hint: str = "")`; `render(out: Callable[[str], None] = print) -> bool` (table `item | file:line | value in the file | found in the workspace | replace with`, then the administrator-ask list; returns True when nothing MISSING and no difference); `write_markdown(directory: Path) -> Path` (`doctor-report.md`, includes "Ask your administrator", the manual-run steps from the spec, UTF-8); `write_suggested(directory: Path, found: Mapping[str, str]) -> Path` (`config/workspace.suggested.yaml` content in `doctor-out/`).

- [ ] **Step 1: Write failing tests** `test_render_table_and_admin_asks`, `test_markdown_has_ask_section_and_manual_steps`, `test_report_never_contains_full_email_or_token` (feed `name@corp.com`, `dapi123`; assert absent), `test_suggested_yaml_written_only_under_out_dir`.
- [ ] **Step 2:** FAIL. **Step 3:** implement (reuse `render` style from `access_check.py`). **Step 4:** PASS. **Step 5:** commit; open PR 2 into `dev`.

---

## PR 3: C2b doctor, workspace half (probes, checks, CLI, notebook)

### Task 7: WorkspaceProbe port, SDK implementation, fake

**Files:** Create `platform/doctor/probe.py`; Test helper `tests/fakes_doctor.py`; Test `tests/test_doctor_probe.py`.

**Interfaces:**
- Produces: `class WorkspaceProbe(Protocol)` with `host() -> str`, `app_exists(name: str) -> bool`, `lakebase_projects() -> list[str]`, `experiment_parent_writable(path: str) -> bool`, `secret_present(scope: str, key: str) -> tuple[bool, bool]` (scope exists, key exists; never the value), `gateway_reachable(base_url: str) -> bool`, `gateway_routes(base_url: str) -> list[str] | None` (None = no free listing); `class SdkWorkspaceProbe(client: WorkspaceClient, http_get: Callable)`; `class FakeWorkspaceProbe` in `tests/fakes_doctor.py` with settable results and exceptions.
- Each method raises nothing but `ProbeError(kind: str)` (`denied|missing|limit|other`, mapped with the same logic as `access_check._kind`; import it rather than copy).

- [ ] **Step 1: Write failing tests** with a fake SDK client: `test_secret_present_never_returns_value`, `test_permission_error_maps_to_probe_error_denied`, `test_gateway_routes_none_when_listing_unavailable`.
- [ ] **Step 2:** FAIL. **Step 3:** implement (`w.secrets.list_scopes/list_secrets` return key names only; `w.apps.get`; `w.postgres.list_projects`; `w.workspace.get_status`). **Step 4:** PASS. **Step 5:** commit.

### Task 8: Environment checks and DoctorRunner

**Files:** Create `platform/doctor/checks.py`, `platform/doctor/runner.py`; Test `tests/test_doctor_checks.py`.

**Interfaces:**
- Consumes: `WorkspaceConfig`, `WorkspaceProbe`, `AccessChecker`, `CodeScanner`, `DoctorFinding`.
- Produces: `class Check(Protocol): name: str; run(config: WorkspaceConfig, probe: WorkspaceProbe) -> list[DoctorFinding]`; checks `HostCheck`, `AppCheck`, `LakebaseCheck`, `ExperimentCheck`, `SecretCheck`, `GatewayCheck` (reachability + model route list vs `model_routes`; UNKNOWN when no listing); `class DoctorRunner(config_loader: Callable[[], WorkspaceConfig], probe: WorkspaceProbe, access: AccessChecker | None, scanner: CodeScanner, logger: Logger)`; `run() -> DoctorResult(findings: list[DoctorFinding], found: dict[str, str])` where `found` feeds the suggested YAML; `DoctorResult.differences() -> list[DoctorFinding]` (value differs from found, or still a placeholder).

- [ ] **Step 1: Write failing tests** `test_missing_workspace_file_is_one_finding_and_other_checks_still_run` (RF1), `test_probe_exception_becomes_unknown_not_crash` (RF2), `test_placeholder_value_is_a_difference_even_when_unreachable` (RF4), `test_secret_key_missing_reported_without_value` (RF3), `test_gateway_without_route_listing_is_unknown`, `test_host_mismatch_gives_replace_with`.
- [ ] **Step 2:** FAIL. **Step 3:** implement; runner wraps each check like `AccessChecker.run()` (log `doctor_check_error` with error type only; one KPI log `doctor_missing_count`). **Step 4:** PASS. **Step 5:** commit.

### Task 9: AccessChecker existing-catalog wording and config defaults

**Files:** Modify `platform/access_check.py` (catalog ask at the `catalog()` method; constructor defaults for `vector_search_endpoint`, `lakebase_project`, app name come from the caller); Create `tests/test_access_check.py` (no dedicated test exists today).

**Interfaces:** `AccessChecker.__init__` signature unchanged; callers pass values from `WorkspaceConfig`.

- [ ] **Step 1: Write failing tests** with a fake `WorkspaceClient`: `test_catalog_not_visible_asks_for_grants_never_create` (RF5; assert "create catalog" absent, "USE CATALOG" and "CREATE SCHEMA" present), `test_catalog_ok_when_use_and_create_schema_granted`, `test_failing_check_is_unknown_and_others_run`.
- [ ] **Step 2:** FAIL. **Step 3:** reword `catalog()` ask ("Use an existing catalog: grant USE CATALOG and CREATE SCHEMA on `<name>`, or tell us which catalog to use"). **Step 4:** PASS (and `tests/test_seed_pack.py` still passes). **Step 5:** commit.

### Task 10: CLI `lighthouse platform doctor`

**Files:** Modify `src/lighthouse_poc/cli.py` (add `cmd_platform_doctor` near `cmd_platform_access_check`, parser entry beside `access`, add to the shared-argument loop at ~line 893); Test `tests/test_cli.py`.

**Interfaces:**
- Consumes: `DoctorRunner`, `DoctorReport`, `SdkWorkspaceProbe`, `_platform(ctx, args)`.
- Produces: `lighthouse --profile databricks platform doctor --catalog C --prefix P --warehouse W [--app-name N] [--databricks-profile NAME] [--out-dir doctor-out]`; writes `doctor-report.md` and `workspace.suggested.yaml` under `--out-dir`; returns 0 only when nothing MISSING and no difference. Unset `--databricks-profile` uses `WorkspaceClient()` default auth (never auto-selects a profile).

- [ ] **Step 1: Write failing tests** `test_doctor_exit_1_when_missing`, `test_doctor_exit_0_clean`, `test_doctor_writes_files_only_in_out_dir` (inject the fake probe via the same factory pattern the CLI tests use).
- [ ] **Step 2:** FAIL. **Step 3:** implement, building the real probe lazily so offline tests never import the SDK. **Step 4:** PASS. **Step 5:** commit.

### Task 11: Notebook step 0a, hand-over exclusion and docs

**Files:** Modify `notebooks/00_workspace_setup.py` (add step 0a before 0b at line ~63; same `lighthouse([...])` helper, stop when non-zero; update the steps table at line 10), `scripts/build_handover.py` (exclude `doctor-out/` and scan for it), `docs/deployment-runbook.md` (new "Run the doctor on the client workspace" section: install, `databricks auth login --host <client-url> --profile <name>`, fill `config/workspace.yaml`, run doctor, read `doctor-out/doctor-report.md`, send the ask list, apply `workspace.suggested.yaml`, rerun), `docs/metrics.md` (rows: Manual fixes during setup, Doctor MISSING count per run, Setup time to first answer; owner Engineer), `docs/portability.md` (coupling-map row for `platform/doctor/probe.py`, bump to 1.4.0 + changelog), `docs/spec-workspace-v2.md` (mark C1/C2 done with PR numbers), `docs/ledger.md`; Test `tests/test_handover.py` (find the existing handover test; add `test_doctor_out_is_excluded`).

- [ ] **Step 1: Write failing test** for the zip exclusion. **Step 2:** FAIL. **Step 3:** implement exclusion, notebook step, docs. **Step 4:** run `python -m pytest tests -q`; all PASS. **Step 5:** commit; open PR 3 into `dev`.

---

## Verification (end to end)

1. `python -m pytest tests -q` passes on each branch (offline; no workspace needed).
2. Offline demo: `lighthouse platform doctor --help`, then run with a fake probe via tests; confirm `doctor-out/doctor-report.md` has the table, the "Ask your administrator" section and the manual-run steps, and contains no full e-mail or token.
3. Personal workspace (user runs; Databricks is demo-only): `databricks auth login --host <url> --profile <name>`, then `lighthouse --profile databricks platform doctor --catalog <catalog> --prefix <prefix> --warehouse <id> --databricks-profile <name>`; confirm every check reports, exit code reflects MISSING.
4. Client workspace: same command from the Windows 11 desktop after filling `config/workspace.yaml`; send the report's ask list to the administrator; rerun until clean.
5. `git status` shows `doctor-out/` untracked-ignored; `python scripts/build_handover.py ...` (dry scan) finds no doctor output.

## Self-review notes

- Spec coverage: goals 1-7 map to Tasks 10/11 (command, notebook, guide), 8 (all checks run), 6 (three outputs), 9 (existing-catalog mode), 5 (code scan), 8 (environment scan). Non-goals respected (no creation, no paid calls, no single-schema mode).
- Open for the implementer, per the spec: exact regex list, class names inside the stated interfaces, wording of asks (reuse `access_check.py` text).
- Not yet read in detail (implementer opens first): `config.py` after line 60, `model_catalog.py`, `scripts/build_handover.py`, `tests/test_cli.py` fake-factory pattern. Tasks 2, 10 and 11 say so where it matters.
