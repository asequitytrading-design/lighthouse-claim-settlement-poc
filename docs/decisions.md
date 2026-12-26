# Architecture decisions

## ADR-001: Environment profiles with one OpenAI-compatible gateway client (2026-11-25)

**Context.** The POC must validate prompt registry and evaluation locally (Ollama models
behind Kong, the organisation's selected AI gateway) and run unchanged on Databricks
(workspace MLflow, Unity Gateway, Free Edition model services).

**Decision.**
- `config/profiles/<env>.yaml` holds everything environment-specific: tracking URI,
  experiment, prompt namespace, gateway kind/base URL/auth, and a map of **logical model
  names** (`small`, `medium`, `judge`, `mock`) to gateway routes or
  model services. Secrets and workspace values come from `${ENV}` references.
- One `GatewayChatClient` speaks the OpenAI chat-completions API to either gateway.
  Auth is an injected `AuthProvider` (`api_key_header` for Kong, `databricks_sdk`
  unified auth for Databricks), evaluated per request so OAuth tokens can refresh.
- The gateway, not the code, picks the physical model. Kong's `ai-proxy` pins it per route
  (the client sends an empty `model`); on Databricks the profile names the model service.
  Runs record the model that actually served each call (`lighthouse.served_models`).

**Consequences.** Swapping a model is a gateway or profile change. Code and tests run
offline with `mock`. A Databricks profile loads without Unity Gateway variables and fails
with a `ConfigurationError` naming the missing variable only when a model is used.

## ADR-002: Kong OSS in database mode for local development (2026-11-25)

**Decision.** Run Kong 3.9.3 with Postgres 16 (`docker-compose.yml`), seeded from
`kong/kong.yaml` with decK `gateway apply`. Postgres holds the live configuration so
routes and plugins can be edited in Kong Manager or the Admin API and persist.
Plugins: `key-auth` (service), `ai-proxy` (per route, statistics on, payloads off),
`correlation-id` and `file-log` (global).

**Consequences.** Git holds the seed, not necessarily the live state; `deck gateway dump`
captures edits for review. Host ports 8100–8102 avoid clashes with local dev servers.
Kong runs 2 nginx workers to fit Docker Desktop's default 2 GB VM next to MLflow.

## ADR-003: Judge model separate from the application model family (2026-11-25)

**Decision.** Local judge route `judge` → gemma4-e4b; qwen3.5-9b is the alternate.
gpt-oss:20b was ruled out as too heavy for the development machine.

**Consequences.** Judge results remain review evidence only; calibrate against SME labels
(see `docs/metrics.md`, LLM judge agreement) before relying on them.

## ADR-004: LLM judges through the same gateway, credentials off call arguments (2026-11-25)

**Context.** MLflow built-in judges call their model directly using an `openai:/` URI and
`OPENAI_API_BASE`/`OPENAI_API_KEY`. During `mlflow.genai.evaluate`, MLflow auto-traces
OpenAI SDK calls and stores call arguments in trace spans. A first implementation passed
the Kong key per call in `extra_headers` and it was persisted in 14 local trace spans.

**Decision.**
- `JudgeBinding` (src/lighthouse_poc/scorers.py) resolves the profile's judge alias to a
  model URI, base URL, credential and inference params. Provider variables are set only for
  the duration of the evaluation and restored afterwards.
- Kong judge routes declare `upstream_model` equal to the model Kong pins, so a drift between
  the profile and the gateway fails loudly (HTTP 400) instead of mislabelling judge lineage.
- Application gateway credentials live on the SDK client (`default_headers` for Kong,
  callable `api_key` for bearer/OAuth). Only `X-Correlation-ID` is a per-call header.
- Ollama's missing JSON mode is handled in Kong (`pre-function`), not in application code.
- Deterministic gates always run alongside judges; judges never gate alone.

**Remediation performed.** Rotated the local Kong key, deleted the old credential, deleted the
14 affected traces and vacuumed the local MLflow database; verified the old key is absent
from MLflow storage and the new key is absent after a full judge run.

**Consequences.** Judge results are comparable between environments (same scorers, profile
decides the route). Local judge runs are slow (~6 min for 6 cases) because one Ollama host
alternates between app and judge models.

## ADR-005: Databricks deployment via Asset Bundle and GitHub Actions (2026-11-25)

**Decision.**
- `databricks.yml` + `resources/lighthouse.yml` deploy a Unity Catalog schema, an MLflow
  experiment and a two-task serverless job (environment version 5): `register_prompt`
  (idempotent, `--if-changed`) publishes the version as a task value consumed by `evaluate`.
- Scripts run from synced workspace files (Git-backed source, no wheel yet); profile inputs are
  passed as `--env KEY=VALUE` script arguments because job-level environment variables are a
  Beta feature that requires environment version 5+ and may not be enabled on Free Edition.
  Only non-secret values are passed this way; model calls use databricks-sdk unified auth.
- The MLflow registry URI is a profile setting (`databricks-uc` on Databricks).
- Job parameters default to `app_model=mock, scorer_mode=deterministic` so the first run needs
  no model access; judges default to the Databricks-managed judge until Unity Gateway is set up.
- Targets: `dev` (development mode, per-user prefixes) and `ci` (the deploying identity's home
  folder; `/Workspace/Shared` fails `validate --strict` because every user can write there) for
  GitHub Actions. CI authenticates as service principal `lighthouse-ci` with OAuth M2M on Free
  Edition (no account admin, so no OIDC federation policy), uses GitHub OIDC when only the client
  ID is set, and falls back to a token secret; actions are pinned to commit SHAs.

**Open questions to verify in a real workspace.** Unity Gateway availability on Free Edition and
whether it exposes chat completions (the quickstart shows the Responses API); service principal
and federation support on Free Edition; managed-judge availability; schema deletion behaviour
with prompts.

**Consequences.** Offline checks cover schema validity (CLI JSON schema) and bundle/code
consistency (tests/test_databricks_bundle.py); `databricks bundle validate` needs a workspace.

**Verified on Free Edition (2026-11-25, CLI 1.24.0, target dev).** Catalog `workspace`; the
bundle created the schema, experiment and job; serverless environment version 5 installed the
dependencies; prompts registered in Unity Catalog; the mock/deterministic run passed 6/6 with
lineage params, linked prompt version and 6 traces. Fixes found by the first deploy:
- `${workspace.host}` resolves empty when the host comes from a CLI profile; scripts now resolve
  `DATABRICKS_HOST` from databricks-sdk auth (`runtime.load_runtime_profile`).
- Serverless runs scripts in an IPython runner where `sys.exit(0)` raises `SystemExit` and fails
  the task; scripts exit only on failure.
- Unity Catalog has no implicit `@latest` prompt alias (NOT_FOUND), which was misread as a
  missing prompt and created identical versions 1–3; `latest()` now uses
  `search_prompt_versions`. Re-runs report `Unchanged`. The three duplicate versions were
  reduced to version 3 (identical template, no aliases, the only version linked to runs).
- Databricks-managed judges (`model_uri: databricks`, `databricks-agents`) work on Free
  Edition: 6/6 cases judged, no errors; on mock outputs Correctness 5/6 and
  ExpectationsGuidelines 4/6 with case-specific rationales, Safety 6/6.
- Unity Gateway is available on Free Edition and serves chat completions; gpt-oss-20b/120b,
  qwen35-122b-a10b, qwen3-next-80b and llama-4-maverick answer, Gemma/Llama-3 endpoints and
  frontier models do not. Qwen3.5 returns content as typed parts, so the client keeps only
  text parts. Bundle defaults: small gpt-oss-20b, medium qwen35-122b-a10b,
  judge gpt-oss-120b. Real run via the gateway (app + judge): 6/6 on gates and
  judges, no judge errors, no Authorization/Bearer strings in traces.
- CI exports `BUNDLE_VAR_*` only when the GitHub variable is set, so empty variables keep the
  bundle defaults.
- First CI deploy from `main` (2026-11-25): authenticated as `lighthouse-ci`, deployed target
  `ci`, registered `workspace.lighthouse.claim_settlement_review` version 1 and ran the mock
  evaluation (`TERMINATED SUCCESS`).

## ADR-006: Developer CLI with prompt references and content-addressed drafts (2026-11-25)

**Context.** The job runs a fixed prompt version and model. Developers need to inspect
versions, edit a prompt, try it on a case and compare it, locally and on Databricks, without
creating a registry version for every edit.

**Decision.**
- A `lighthouse` console script (`src/lighthouse_poc/cli.py`) is the developer entry point;
  scripts stay as job entry points. Commands share the profile, registry and assistant code
  with the job.
- One prompt reference syntax everywhere: `<version>`, `@<alias>`, `latest`, `file:<path>`
  (`src/lighthouse_poc/prompts.py`). Ambiguous input (e.g. `v3`, bare `champion`) is rejected.
- Drafts are unregistered and labelled `draft-<sha256[:8]>` of their text; the label is the
  prompt version in logs and trace tags. Only registered versions can be approved.
- `try` runs one golden case as its own trace (`lighthouse.kind=try`) and applies the
  deterministic gates; it is a smoke test, not review evidence.
- Interactive output is concise; `-v` adds the structured JSON logs. Errors are typed and
  exit with code 2; gate failures exit with 1.
- Planned: `eval` with `--baseline` (step 2), then `promote` that records the approval on the
  prompt version and run before moving `@champion`, with the assistant and job loading
  `@champion` (step 3).

**Consequences.** Unity Catalog returns protobuf timestamps for prompt versions where the MLflow
server returns epoch milliseconds; the CLI handles both. Reading another identity's schema
(e.g. the CI schema) needs an explicit grant.

## ADR-007: MLflow UI AI Gateway endpoints call Kong (2026-11-25)

**Context.** The MLflow 3.18 UI (Playground, judges, automatic evaluation) only lists models
registered as MLflow AI Gateway endpoints. Developers and reviewers want to author prompts and
judge traces in the UI with the same local models the code uses.

**Decision.**
- UI endpoints are OpenAI-provider endpoints whose base URL is a Kong route
  (`http://kong:8000/ai/<logical-model>`) and whose model name is the model Kong pins for that
  route. Kong remains the authenticating, routing gateway; MLflow's gateway is a client of it.
- Kong's pre-function maps `Authorization: Bearer` (the only credential the MLflow gateway
  sends) to `apikey` before key-auth and strips it from the upstream request. It also defaults
  `reasoning_effort` to `none` when the caller does not set it.
- The MLflow server encrypts stored API keys with `MLFLOW_CRYPTO_KEK_PASSPHRASE` from `.env`,
  and allows private, plain-http upstream base URLs, because the traffic stays on the Docker
  network.
- Endpoints enable usage tracking into the experiment being worked on, so UI trials become
  traces that UI judges can score.
- MLflow artifacts are proxied by the server (`--artifacts-destination`).

**Consequences.** Verified: gateway → Kong → Ollama answers in about 1.6 s; usage tracking
writes `gateway/<endpoint>` → `provider/...` traces without the Kong key. The 3.18 UI cannot run
a prompt version over a dataset, so batch evaluation stays in code (`lighthouse eval`, planned).
The Kong key is stored in MLflow (encrypted) in addition to `.env`.

## ADR-008: Review score = hard gates + weighted rubric + LLM judges (2026-11-25)

**Context.** Reviewers need one comparable number per prompt version and model, without
letting an LLM judge override deterministic safety checks or approve a release.

**Decision.**
- An evaluation spec per use case (`config/evals/<name>.yaml`) declares the adapter, the
  dataset, the hard gates, the weighted rubric, the judges and the scoring weights. The spec
  digest is logged as `scorer_version`.
- Hard gates are deterministic and blocking: a failed gate makes the case score 0 and the run
  BLOCKED. Rubric criteria are deterministic and weighted (0..1, partial credit for expected
  fields). Judges are MLflow built-ins (Guidelines, ExpectationsGuidelines, Safety,
  Correctness) on the profile judge model; yes = 1, no = 0; errors are excluded and counted.
- Combined per case = rubric_weight × rubric + judge_weight × judges (default 0.6 / 0.4);
  rubric only when no judge produced a verdict. The run's mean combined score is compared with
  `pass_threshold` (default 0.8): BLOCKED, NEEDS WORK or READY FOR HUMAN REVIEW.
- Every criterion is an MLflow scorer (`gate_*`, `rubric_*`, `judge_*`) with a rationale, and
  the combined score is logged on each trace as a CODE assessment, so the UI shows the whole
  basis of the score.
- The verdict is review evidence only. Approval stays a separate human step (`promote`, step 3).

**Consequences.** Weights and thresholds are per spec and must be agreed with the claims SME;
the defaults are a starting point. Judge rationales are model-generated and are reviewed, not
trusted. A spec change produces a new `scorer_version`, so runs scored by different specs are
not compared as equals.

## ADR-009: Review gate with an evidence-bound approval record (2026-11-25)

**Context.** The design requires that only an approved prompt reference reaches the agent,
and that each decision is bound to exact versions and run evidence. An alias alone does not
record why it moved.

**Decision.**
- `lighthouse promote` approves or rejects one registered version based on one `lighthouse eval`
  run. Approval needs: a registered version, a finished eval run of the same name and version,
  verdict READY FOR HUMAN REVIEW, 100% hard gates, and an unchanged spec digest. Rejection only
  needs the run to match the version.
- *Amended 2026-12-23 (X-80):* approval also needs the run to have scored every case of its dataset (no `--limit`
  subset) and every judge of its spec to have run without error. A run that does not record this is run again.
- The record (`approvals/<record_id>.json`) is an artifact on the evaluation run, so every
  decision is kept next to its evidence. `lighthouse_approval_*` tags on the run and the prompt
  version hold the latest decision for listing. On approval, the alias moves last; the previous
  target is recorded for rollback.
- Reviewer and rationale are mandatory free text; the local OS user is recorded as
  `recorded_by`. There is no identity verification in the POC.

**Consequences.** Verified locally and on Unity Catalog. Unity Catalog differences that were
found and handled: prompt tag keys cannot contain dots, and versions are returned without
aliases (resolved through `load_alias`). Write order means a failed alias move leaves a record
that names the intended alias; re-running promote completes it. Open: binding the reviewer to an
authenticated identity (Databricks user or service principal) and separating the author from
the approver.

## ADR-010: Consumers load @champion and fail closed; the job evaluates against it (2026-11-25)

**Context.** Approval only matters if consumers use the approved version. The job still
evaluated a fixed, just-registered version.

**Decision.**
- The agent serves `<prompt>@champion` (`published_assistant`). Without an approved version it
  raises a `ConfigurationError`; there is no fallback to `latest` or a fixed number, because
  that would serve an unreviewed prompt.
- `lighthouse try` and the notebook default to `@champion`; scripts accept references.
- The job keeps testing what Git changed, while also checking the published version. The job's
  `evaluate` task runs `lighthouse eval` on the registered version with `--baseline @champion
  --baseline-optional`: the champion is re-scored on every run (regression after gateway or
  model changes), and the candidate's run is the evidence `lighthouse promote` needs. With no
  champion yet, or when the champion is that same version, the baseline is skipped with a
  notice. A BLOCKED candidate fails the task.

**Consequences.** The first approval on each environment is a manual `promote` (by design). The
job's runtime roughly doubles once a champion exists and differs from the candidate.

## ADR-011: Seeded UI demo state and UI-runnable code judges (local) (2026-11-26)

**Decision.** `scripts/seed_ui_demo.py` idempotently creates the local UI state: gateway
endpoints for the Kong routes, with app endpoints tracking into `/lighthouse-ui-sample`;
`claim_intake_triage` v1 and v2 with `@candidate`; prompt-experiment links; the golden dataset;
and registered judges. Custom code judges (`src/lighthouse_poc/ui_judges.py`) mirror the
triage spec's gates and rubric so reviewers can run them on any trace from the Judges page.
They are self-contained because MLflow stores and re-creates only the function body, and they
accept dict, JSON-string and chat-completion outputs. LLM judges use `gateway:/kong-judge`.

**Consequences.** `MLFLOW_SERVER_ENABLE_CUSTOM_SCORERS=true` is set on the local server only:
it executes registered code. The UI judge copies duplicate the spec criteria; tests check that
they agree on fixtures, and `lighthouse eval` remains the scoring of record. The seed never sets
`@champion`.


## ADR-012: AI Marketplace data platform on Unity Catalog with Alembic migrations (2026-11-27)

**Decision.** The AI Marketplace stores what it produces in Unity Catalog, in three schemas per
environment: `ai_marketplace` (model catalog, use cases, release decisions, migration audit),
`ai_observability` (model invocations, evaluation summaries, vector queries, dashboard views)
and `ai_knowledge` (documents, embedded chunks, vector index). A schema prefix (`dev_<user>_`)
separates personal dev schemas inside the Free Edition `workspace` catalog. Structure changes
are **Alembic revisions** run on a SQL warehouse through `databricks-sqlalchemy`
(`lighthouse platform db …`, `src/lighthouse_poc/platform/alembic`). Revisions use placeholder
names per environment, re-runnable statements (Delta DDL is not transactional), and carry
their own data migration (e.g. `0002`: add a column, backfill it). Before every upgrade or
downgrade the runner records each table's Delta version (`schema_migration_audit`) so data
can be restored with `RESTORE TABLE`. Reference data is not migrated: the model list is YAML
in Git, synced as a type-2 history (`lighthouse platform models sync`). Tables use column mapping,
change data feed and liquid clustering. Design: `docs/ai-marketplace-platform.md`.

**Alternatives.** Liquibase OSS Databricks extension: mature change management, but Java/JDBC on
serverless and changelogs outside the Python stack. A hand-written runner: no revision graph,
offline SQL or ecosystem. Bundle-managed tables: Asset Bundles do not manage table DDL changes.

**Consequences.** One migration runner at a time (notebook or a job with `max_concurrent_runs: 1`).
Every structure change is reviewed as offline SQL (`platform db sql`) and tested offline
(`tests/test_platform.py`). Verified on Free Edition on 2026-11-27: upgrade, idempotent sync,
downgrade/upgrade round trip and restore points.

## ADR-013: Every model call through Unity Gateway, attributed by request tags; self-managed embeddings (2026-11-27)

**Decision.** Chat and embedding models are called only through Unity Gateway by Unity Catalog
model service names, listed in `config/model_catalog.yaml` (approved / candidate / unavailable /
retired). Each call carries a `Databricks-Ai-Gateway-Request-Tags` header (`lh_event_id`,
`lh_use_case`, `lh_purpose`, `lh_environment`, `lh_prompt_version`). The same event ID keys a
row in `ai_observability.model_invocation` with the domain context only the application knows,
such as prompt version, evaluation run and synthetic case ID. Views join it to
`system.ai_gateway.usage`, preferring the gateway's tokens and latency. Vector Search uses a
Delta Sync index with a **self-managed** embedding column: chunks and queries are embedded by
`embed-default` (`system.ai.qwen3-embedding-0-6b`, 1024-d) through the gateway.

**Alternatives.** Vector Search managed embeddings (`databricks-gte-large-en`) call a serving
endpoint directly, outside the gateway's usage, limits and audit trail. Logging tokens only in
our own table duplicates the system table and misses calls made by other tools.

**Consequences.** Gateway usage rows arrive with a delay, so dashboards show `gateway_confirmed`
filling in later. Changing the embedding model means re-embedding and re-syncing the index
(new `embedding_model_service` triggers the chunk MERGE update). No prompt or response text is
stored in observability tables.

## ADR-014: Cost from a Git rate card; observability dashboard as code (2026-11-27)

**Decision.** Model cost is computed, not imported: `v_model_call_cost` multiplies the gateway's
input and output token counts by the rate in force on the call's date, from
`ai_marketplace.model_price`. Rates live in `config/model_pricing.yaml` (reviewed in pull requests,
effective-dated, `price_source` illustrative / list / contract) and are mirrored by one MERGE in
`lighthouse platform models sync`. The AI/BI (Lakeview) dashboard is generated by
`lighthouse_poc.platform.dashboard` and deployed by notebook 04 (create or update by path, then
publish). All charts aggregate one call-grain dataset so page filters and click-to-filter work
across the page; latency percentiles come from a separate SQL-aggregated dataset.

**Alternatives.** `system.billing.usage` gives DBUs per serving endpoint, not per gateway request,
use case or prompt version. Hard-coding prices in a view hides history and review. A dashboard
built only in the UI cannot be reviewed, recreated per schema prefix or kept in sync with
schema changes.

**Consequences.** Cost figures are only as good as the rate card; the shipped rates are
illustrative and say so (`price_source`, dashboard text). A price change is a new row, so past
cost stays stable. UI edits to the dashboard draft are overwritten by the next deploy unless
they are moved into code or made on a clone.

## ADR-015: Attribution in every code path; local copy of gateway usage (2026-11-27)

**Decision.** Every gateway client (`GatewayChatClient`, `GatewayEmbeddingClient`) takes its request
tags from a usage tracker (`lighthouse_poc.usage`) instead of from callers. Context has three
levels: profile defaults (`platform.use_case`, `platform.environment`), the active run
(`tracked_run`: activity `try` / `eval` / `notebook`, prompt version, MLflow run ID; process-wide,
because MLflow evaluates cases in worker threads), and the current case (`case_scope`, set by
the assistant). Tags: `lh_event_id`, `lh_use_case`, `lh_purpose`, `lh_activity`,
`lh_environment`, `lh_prompt_version`, `lh_run_id`, `lh_model_key`. LLM judges called inside
MLflow get the run's tags through the scorer `extra_headers`. App calls are recorded and written
to `model_invocation` once per run (`UsageRecorder`, Databricks profile only, skipped with a
warning while the platform schemas are behind head; write failures are logged and reported,
never raised, so evaluation evidence is not lost). Revision 0004 adds
`ai_observability.gateway_usage`, an incremental MERGE copy of `system.ai_gateway.usage` with
every tag as a column, which the views and the dashboard read. It is refreshed by the hourly
job `lighthouse-platform-usage-sync`, notebook 04 and `lighthouse platform usage sync`.

**Alternatives.** Passing tags at each call site misses paths (the first version did: 49 calls
were unattributed). Reading the system table directly costs about 2 s of planning per query
(measured 2.6 s vs 0.4 s for the same 107 rows in Delta). A materialized view over a system table
needs a pipeline and adds no tag columns. Partitioning tables of a few KB would only add small
files.

**Consequences.** Dashboard and usage queries run about 4-5× faster (`v_model_call_cost`
3.0 s → 0.6 s). The copy is as fresh as its last sync, on top of the system table's own delay
(observed 10-40 minutes). Judge calls have no application event, so their attribution relies on
gateway tags. MLflow's pre-flight call of `predict_fn` is a real model call and is recorded.
Calls made before 2026-11-27 stay unattributed: system table rows cannot be re-tagged.

## ADR-016: Record every evaluation and review decision in the experiment and in Unity Catalog; capability-checked features (2026-11-27)

**Decision.** `lighthouse eval` (and so notebook 05) records each run in five places beyond the
run itself: the evaluated prompt version linked to the run and every trace; the golden set as an
MLflow evaluation dataset (a Unity Catalog table `<catalog>.<prompt schema>.<spec>_golden` on
Databricks; the run is evaluated against it when it uses the whole set); the spec's LLM judges
registered in the experiment (Scorers tab); optionally (`--review-session`) a Review App
labeling session with the run's traces and a `lighthouse_release_review` label (ready /
needs_work / reject); and `eval_run` + per-case `eval_case_result` rows in Unity Catalog.
`lighthouse promote` adds the decision as a HUMAN assessment on every trace of the evidence run
and a `release_decision` row. Each MLflow feature is capability-checked
(`lighthouse_poc.experiment_assets`): when the workspace does not offer it, the step reports
`SKIPPED` with the reason and the run continues, so the same code works on Free Edition and starts
using the feature on an enterprise workspace. Unity Catalog rows go through `PlatformWriter`
(schemas at head, failures logged and reported, never raised).

**Judge registration.** The experiment only accepts Databricks-served judge models, so the
registered copies name the Databricks endpoint of the same model (`system.ai.gpt-oss-120b` ->
`databricks:/databricks-gpt-oss-120b`) and carry no gateway headers; evaluations keep calling the
judge through Unity Gateway with request tags (ADR-015). A judge served elsewhere (Kong) is not
registered.

**Alternatives.** Evaluating every run against the dataset object would break `--limit` smoke runs
(the dataset holds the whole set). Writing UC rows from MLflow later (a sync job) would delay the
data and duplicate the review logic.

**Consequences.** One notebook 05 run fills the Prompts, Datasets, Scorers and Review App views and
the UC tables. The human approval itself is still recorded only by a person running `promote`.
The job script `scripts/evaluate.py` (no evaluation spec) does not write these records yet.

## ADR-017: Experiment traces stored in Unity Catalog (2026-11-27)

**Decision.** On Databricks the experiment is activated through `lighthouse_poc.tracking.activate_experiment`,
which links it to Unity Catalog trace tables next to the prompts (profile `mlflow.trace_storage`):
`<catalog>.<prompt schema>.<prefix>_otel_spans`, `_otel_logs`, `_otel_annotations`,
`_trace_metadata`, `_trace_unified`, with prefix `lh_<experiment name>`. Spans, judge assessments
and human labels are then governed by Unity Catalog and queryable with SQL. The CLI, the evaluation
job and notebook 05 use it.

**Constraints found (Free Edition, 2026-11-27).** Schema-level trace locations are disabled; the
table-prefix form works. An experiment that already holds traces cannot be linked, so the bundle
adds a new experiment `lighthouse-claim-settlement-poc-uc-<target>` (job and notebook 05 default)
and keeps the old one as a read-only archive. If linking fails the experiment is activated with
MLflow-managed storage and the reason is logged and printed (ADR-016 capability rule).

**Consequences.** Verified live: eval with judges, gate/rubric assessments, prompt links, Review App
sessions, HUMAN assessments, `search_traces` by run, and the UC result rows all work with UC-stored
traces. Old traces stay in the archive experiment (Databricks' migration tool can move them).

## ADR-018: Agents package, Databricks managed MCP tools, synthetic claims schema (2026-11-27)

**Decision.** Agents live in `src/lighthouse_poc/agents/`: `core/` (tool contract, later the loop and
guardrails), `tools/` (a minimal MCP client and tools backed by Databricks managed MCP servers) and
one folder per agent (`claims_copilot/`). The copilot's tools are Databricks-managed MCP servers, so
nothing is hosted by us: `get_claim_case` (UC function, UC-functions server), `search_guidance`
(knowledge index, Vector Search server; query embedded through Unity Gateway because the index uses
self-managed embeddings; passages below similarity 0.52 are not returned) and `ask_portfolio`
(Genie space, Genie server). Revision 0005 adds schema `<prefix>ai_claims` (stand-in for the client's
claims lakehouse, synthetic only): `claim_case` (40), `claim_document` (160) and the
`get_claim_case` function. The schema holds tool functions only, because the UC-functions MCP
server exposes every function in it. The Genie space is created idempotently
(`lighthouse platform genie ensure`) and found by title, or pinned with `LIGHTHOUSE_GENIE_SPACE_ID`.

**Alternatives.** Our own MCP server (more control, but hosting and auth to run); the `mcp` SDK
(SSE sessions are not needed for tools/list and tools/call on managed servers); direct SDK calls
without MCP (the meeting asked for MCP, and MCP keeps tools portable to Agent Bricks and other
clients).

**Consequences.** Genie answers take 10-20 s and cold calls up to 8 s: the demo needs a warm-up.
The Vector Search MCP server accepts a vector or text, not both (no hybrid through MCP). Genie lists
spaces with a delay and renames duplicate titles, hence lookup by title prefix, oldest first.

## ADR-019: Demo app on Databricks Apps with Lakebase sessions and a guidance-only semantic cache (2026-11-27)

**Decision.** The demo runs as one Databricks App (`lighthouse-demo-<target>`, bundle resource):
lighthouse-api (FastAPI) serving the built React UI, as the app's service principal with
least-privilege Unity Catalog grants (`lighthouse platform app grants`), a SQL warehouse, the Genie
space and a Lakebase database as app resources. Sessions and the semantic cache use one Postgres
contract: Lakebase on Databricks (OAuth token as password, own schema `lighthouse_app`, pgvector
installed once by the instance owner), Docker Postgres + pgvector locally, SQLite + in-memory cache
for quick tests; an unreachable Postgres falls back to SQLite instead of failing the app. The cache
holds guidance answers only (never case data), keyed by query embedding within index + embedding
model, hit at cosine >= 0.95, 24 h TTL. `scripts/demo_env.py up|down|status` starts and stops the
app and the Lakebase compute.

**Measured (Free Edition, 2026-11-27).** Guidance turn 25 s from a laptop vs 7.6 s on Apps; with a
cache hit 1.8 s (tool 0.47 s). Sessions survive an app restart on Lakebase.

**Free Edition constraints.** Lakebase instances are autoscaling projects at 1 CU; the instance
stop API and the auto-suspend timeout are not available on this tier, so `down` disables the
branch endpoint (compute idle). The app identity cannot create in `public`.

**Consequences.** Turns are serialised (one process-wide usage tracker): fine for one presenter;
multi-user hosting needs per-request trackers. Chat history in SQLite mode is lost on restart.

**Addendum (2026-11-27): live settings.** Revision 0006 adds `<mkt>.app_config`; notebook 06 writes
validated settings (session store, default model, semantic cache and threshold, grounding check,
Genie) and the running app re-reads them at most once a minute when requests arrive (background
thread for chat; no polling while idle), rebuilding only the store/cache or the copilot. A notebook
cannot call the app API (Apps accept OAuth user tokens), hence the table as the control channel.
Verified live: model switch and cache off/on applied without restart.

**Update (2026-12-23, X-104).** An autoscaling Lakebase project can be bound to the app as a `postgres` resource
(`lakebase.bind_as_app_resource: postgres` with the database's resource ID); `true` stays the `database` resource of a
provisioned instance and `false` binds nothing (the app finds the project by name). Binding is opt-in: it needs Can
Manage on the project, and an app bound with `database` is never switched, because the two make separate roles.
`lighthouse platform lakebase check` reports read-only what a project has of what the app needs.

## ADR-020: Prompt Registry, evaluations and dashboard in the demo app; publish as a separate gated step (2026-11-29)

**Context.** The demo UI showed the copilot plus thin playground, evaluation and dashboard pages.
The engagement lead asked for the prompt lifecycle and evaluation evidence to be visible in the
app the way they are in MLflow, with the review/approve/publish flow we already built (ADR-009),
a Playground that can only run released prompts, and the Lakeview dashboard's drill-down filters.

**Decision.**
- Sidebar order: Playground, Claims Copilot, Prompt Registry, Evaluations, Dashboard.
- **Prompt Registry** (`api/registry.py`): prompts in the profile's registry location (UC:
  the prompt's catalog.schema), versions with template, aliases, tags, review record, eval runs
  and a sentence diff. Status per version: published (`@champion`), approved, rejected, pending
  review. The review flow reuses `evidence_checks` / `ApprovalService` unchanged: *review* runs
  the checks without writing; *decide* writes the approval or rejection record (run artifact,
  run + version tags) and, for an approval with "publish now", moves `@champion`; the
  release_decision row and HUMAN assessment (`approval.record_decision`, shared with
  `lighthouse promote`) are written after the response because trace search is slow.
- **Publish as its own step** (`ApprovalService.publish`): moves the alias only for a version
  whose latest decision is an approval, so "approve now, publish later" keeps ADR-009's rule that
  the alias never points at an unapproved version. Publishing from the UI resets the copilot so
  its handoff tool loads the new `@champion` on the next turn.
- **Playground**: model dropdown + prompt dropdown listing published prompts only, one entry per
  prompt at its `@champion` version; the template is resolved on the server (never sent by the
  browser); input is a synthetic case (same user turn as the assistant) or free text; output is
  checked with `output_issues` (shared with `ClaimSettlementAssistant`).
- **Evaluations** (`api/evaluations.py`): runs table (Unity Catalog `eval_run` + latest
  `release_decision`), run overview (UC summary, per-criterion pass rates, MLflow params and
  metrics), evaluation results (per case scores from UC + request, response and every assessment
  with its rationale from the MLflow traces, cached 10 minutes, prefetched by the warm-up),
  compare 2-4 runs.
- **Dashboard** (`api/usage_dashboard.py`): the Lakeview pages (Overview, Model drill-down) over
  the same call-grain dataset with the same filters (date range, model, use case, activity,
  purpose, status) and click-to-filter. Only the time window goes to SQL; filters and aggregates
  run in Python on the cached rows (exact nearest-rank percentiles), so filter changes need no
  warehouse query. One 90-day window is cached (stale-while-revalidate: an expired cache is
  served at once and refreshed in the background); shorter windows are cut from it. `platform/dashboard.py` stays the source of the Lakeview dashboard; keep the
  two in step when either changes.

**Consequences.** The review flow needs the identity of the app to read the experiment's runs
and traces and to set prompt tags and aliases. Locally that is the developer's login. The
Databricks App's service principal is granted only `USE SCHEMA, EXECUTE` on the prompt schema
(ADR-019), so on Apps the review and publish calls are refused (the UI shows the error) until it
is granted `MANAGE` on the prompt schema and edit rights on the experiment, or the app acts on
behalf of the signed-in user. `recorded_by` takes the forwarded user (`X-Forwarded-Email`) when
present. First registry listing on Unity Catalog takes ~20 s (one lookup per version); cached 5
minutes and invalidated on every write.

**Addendum (2026-11-29): register and evaluate from the app; developer CLI page.** The Prompt
Registry registers edited text as the next version (refused when empty, without a change note,
or identical to an existing version; tags record the base version and who registered it) and
starts evaluations. An evaluation job runs `python -m lighthouse_poc.cli eval --json` for one
registered version in a child process (`api/jobs.py`): the CLI path unchanged, its own usage
tracker (activity `eval`), one job at a time with a queue, cancel, progress parsed from the CLI's
stderr, and the result (run ID, verdict, combined score) from its JSON. Jobs are in memory; their
MLflow runs and Unity Catalog rows persist. Drafts (`file:`) stay CLI-only and can never be
approved. Each version shows its next step (evaluate, review, publish, or create a new version),
and a "Developer CLI" page lists the equivalent commands filled from the app's profile; the run
and new-version dialogs show the CLI command for the chosen options. On Databricks Apps the same
permission gap as approve/publish applies (the service principal needs to register prompt versions
and write experiment runs).

**Addendum (2026-11-29, evening): use cases, new prompts, datasets, testing unpublished versions.**
- *Use cases are evaluation specs.* Gate, rubric and judge types are use-case agnostic; each use
  case configures them in `config/evals/<use case>.yaml` with a golden set. The app shows them
  read-only (Evaluations → Use cases & scoring): specs are reviewed config, so prompt authors cannot
  weaken how their prompt is judged. Second built-in use case: `claim_evidence_request` (spec,
  6-case golden set, prompts v1 BLOCKED for missing `evidence_basis`, v2 READY).
- *New prompt* creates version 1 of the prompt for a use case without one, named like the profile's
  prompt (`<catalog>.<schema>.<spec prompt_name>`) so `lighthouse eval` finds its spec; template
  variables must be golden-set inputs.
- *Playground for authors:* a Published / In development switch; development lists registered
  versions that are pending review or approved (never drafts, never rejected), labelled as not
  reviewed. Messages are built by the evaluation's own `chat_messages`, and the output is checked
  with the use case's hard gates, so the Playground shows whether the evaluation would block it.
- *Datasets:* besides the reviewed golden set, a use case can have MLflow evaluation datasets in
  Unity Catalog, named `<use case>_<name>` (listed from `information_schema.tables`; Databricks'
  managed-evals API has no search by name), created and extended from the app (JSONL, validated
  against the prompt variables). A run can use one (`--dataset mlflow:<name>`); the dataset is
  recorded on the run and the UI warns that approvals should rest on the golden set unless the
  dataset was reviewed. Fixed: `load_records` fetched `mlflow:` datasets with a `filter_string`
  search that Databricks rejects; it now fetches by name.

**Addendum (2026-11-29, late): dataset versions (Alembic 0007).** UC evaluation datasets are edited
from the app (add, edit, delete records; staged, then saved with a required note). Every save is a
logical dataset version recorded in `<mkt>.eval_dataset_change` (version, Delta version, content
digest, counts, note, author; no record content); Delta history and time travel provide the
snapshots, so Compare shows added / removed / changed records side by side (matched by
`tags.case_id`, else inputs). An edit is delete + merge, so removed expectation keys really go.
Evaluation runs on a UC dataset record `dataset_version = digest:<8>`, mapped back to "vN" in the
app; such runs no longer merge their records into the golden set's UC copy (`<use case>_golden`),
which stays a copy of the reviewed file. Writes require the change log: until 0007 is applied,
creating or editing datasets is refused with the upgrade command. Note: while a workspace is behind
the code's migration head, `PlatformWriter` skips all platform records (usage, eval rows) by design.

**Addendum (2026-11-29, night): consistency checks between datasets, prompts and use cases.** One
rule set (`api/datasets.compatibility`), enforced in the API (so the CLI-equivalent paths are
protected too) and mirrored in the UI. Errors block: records without the use case's inputs (create,
add, edit), template variables the golden set does not provide (new prompt and new version), and a
run whose dataset does not provide the prompt version's variables (checked before the job starts,
`GET /api/evals/check`). Warnings allow but explain: `expected_fields` naming fields the use case's
output does not define (the rubric would count them as misses), inputs the prompt does not use, a
version without variables, required output keys not mentioned in the template.

**Addendum (2026-11-29, night): golden sets are owned in the app (roadmap R1; supersedes "golden
sets reviewed in git").** Developers own their use cases' data. Each use case's golden set is the
UC evaluation dataset `<catalog>.<schema>.<use case>_golden`. **Adopt** (once) baselines it as v1:
it reuses the table evaluations already kept, or creates it from the spec's seed file; from then
on it is edited and versioned in the app like any dataset (change log, Compare). Evaluations
default to it: the API passes it explicitly, and `lighthouse eval` without `--dataset` uses it when
it exists on Databricks (seed file only for the very first run, which creates it); runs record its
digest as `dataset_version`, so approvals pin the golden version. A run on a UC dataset never
writes into the golden set. The seed file remains as the bootstrap for new workspaces. Next on the
roadmap: use cases and scorers as owned platform data (R2, R3), access hierarchy (R4).

## ADR-021: Vendor portability through ports, tracked in a versioned coupling map (2026-11-30)

**Context.** A client may move from Databricks to AWS or Snowflake while keeping MLflow. An
inventory at `b73759a` found about two thirds of the code portable (business logic, API, UI, agent
loop, evaluation engine, approval gate) and the coupling concentrated in the platform data layer
(Delta SQL dialect, system tables, Delta time travel), the agent tools (managed MCP servers) and
hosting/auth.

**Decision.** Vendor services are reached only through ports (ModelGateway, UsageTagging,
UsageSource, PlatformStore, DatasetStore, PromptRegistry, TraceStore, ToolProvider, VectorIndex,
TextToSQL, SessionStore, Identity, Hosting, Dashboards, HumanReview); Databricks is one
implementation chosen by profile (extends ADR-001). `docs/portability.md` is the versioned coupling
map (module class P/A/R/O, port, vendor candidates, SQL hotspots, changelog); every change touching
a vendor service updates it and bumps its version. New features must not depend on vendor-only
capabilities for their data model (e.g. dataset versions keep their own snapshots rather than Delta
time travel). Roadmap R13 does the work first, in the order listed in the map.

**Consequences.** A migration becomes new port implementations plus data movement, estimated in
weeks rather than a rewrite. Slightly more indirection in platform code; vendor conveniences stay
optional and capability-checked.

**Addendum (2026-11-30, R13 steps 1-5).** Five ports now exist, each chosen in the profile's
`platform` section (no vendor branches in code): `dialect` (PlatformStore: named queries in
`platform/queries.py`, vendor SQL in `platform/dialect.py`), dataset versions in our own
`eval_dataset_snapshot` table (Alembic 0008; Delta time travel only as an optional extra for older
versions, version refs `v<n>` / `d<n>`), `usage_source` (gateway call log into `gateway_usage`),
`tool_provider` (+ `mcp_servers`) for the agent's MCP servers, and `identity` (+ `identity_header`)
for who pressed a button. Defaults reproduce today's Databricks behaviour exactly. Snapshot writes
are best effort: until 0008 is applied they are SKIPPED and dataset saves still succeed. Note that
the platform writers skip all records while the schema is behind head, so 0008 must be applied
with (or before) deploying this change. Dialect-aware migrations (step 6) wait for the first
non-Databricks target.

**Addendum 2026-11-30 (R13 step 6: Postgres as the second target).** One revision chain serves
every dialect: revisions stay written in the Databricks SQL subset (the authoring dialect, run
as written on Databricks; a test pins the checksum of the applied revisions 0001-0008) and
`SqlDialect.ddl()` translates each statement for Postgres (types, comments, generated columns,
`CLUSTER BY` → index, view replacement with dependent views restored, `percentile_approx`).
What cannot be translated fails closed and the revision gives a `per_dialect(...)` variant, or
`None` with a reason (the gateway system-table backfill). Rejected: a second revision chain per
dialect (two copies of every table drift) and a neutral schema DSL (rewrites applied revisions and
risks changing Databricks SQL). Writers (model catalog, rate card, app settings, usage events) build
their SQL through the dialect; Databricks output is byte-identical. Postgres runs each revision in a
transaction; Delta restore points are Databricks-only (SKIPPED: backups / PITR). Usage recording now
depends on the profile having a platform store, not on the gateway vendor. Proven on a real local
Postgres (`local-postgres` profile, `tests/test_postgres_platform.py`). The services without a code
seam (Vector Search, Genie, managed MCP backends, Lakeview, Review App) are mapped to AWS candidates
as dated pointers in `docs/portability.md`, with a lift-and-shift tooling plan (roadmap R15).

## ADR-022: One pagination contract for every list (2026-11-30)

**Context.** Lists in the demo app rendered every row. Fine at demo size, slow and long as runs,
calls, records and versions grow (roadmap R14; CLAUDE.md UI-list rule).

**Decision.** One shared control (`Pagination` in `web/src/components/ui.tsx`): page size 10
(default), 25, 50, 100; previous/next; "x-y of N". Search and filters apply before paging and reset
to page 1 (`usePageState(resetOn)`). Lists that can grow without bound page on the server:
`GET /api/evals/runs?limit&offset&prompt&version&model&verdict` returns `{runs, total, limit, offset,
facets}` (facets give the filter choices over all runs; without `offset` and filters the endpoint
keeps its earlier plain list), and `GET /api/dashboard/calls?limit&offset&<filters>` pages the
drill-down's individual calls from the cached window. Short lists (prompts, versions, use cases,
datasets, dataset versions, per-run cases, compare cases, latency table, rate card) page in the
browser with `usePagination`. Dataset records stay loaded in full because editing, copying and the
consistency checks need every record; the table pages them in the browser.

**Consequences.** Every new list uses the same control and contract. Server paging uses
`LIMIT/OFFSET` through the dialect; a cursor can replace it if offsets become slow. Records move to
server paging once records are read from our own tables rather than the MLflow dataset API.

## ADR-023: One catalogue of user-facing errors (2026-11-30)

**Context.** When the Free Edition daily compute limit locked the warehouse, the Dashboard and
Evaluations pages showed a bare "500 Internal Server Error", and the Datasets page silently listed
only the seed files, as if no saved datasets existed. People use this app; a failure must say
what happened, what state the system is in and what to do, without blaming the user or exposing
technical internals.

**Decision.** `src/lighthouse_poc/api/errors.py` holds an ordered catalogue of rules (regex over the
exception's causal chain, exception type names, or error categories) that map a failure to a notice
`{code, status, title, message, action, retryable, reference}`. Covered: daily compute limit, rate
limits, warehouse unavailable, Lakebase/session store, expired sign-in, permission denied, setup
incomplete (missing table/schema = migration not applied), no published version, prompt registry,
model endpoint, agent tools, time-outs, unreachable services, configuration, and a generic fallback.
`install_error_handlers` answers every unhandled exception and every 5xx `HTTPException` with the
notice (the endpoint's status is kept; deliberate 4xx wording is left alone); chat error events and
mid-stream failures get the same notice. The reference is logged with the error code and exception
type, so an administrator can find the cause; raw exception text never reaches the browser. The web
app shows every failure through one `ErrorNotice` (`ui.tsx`): amber for temporary conditions, red
otherwise; `ApiError`/`noticeOf` in `api.ts` also cover failures without a server notice (offline,
the app stopped behind the proxy). A partial result names what is missing (the dataset listing
returns `notice` when the Unity Catalog part could not be read).

**Consequences.** A new failure mode gets a rule and a test in `tests/test_api_errors.py`, not an
endpoint-specific message. Wording rules: polite ("please"), factual about what still works and
that nothing was lost (only when true), one next step, the administrator named for anything the
user cannot fix.

## ADR-024: Client workspace setup ships with the demo state and an access check (2026-11-30)

**Context.** A client workspace is set up from a zip by a developer and a DevOps engineer who run
notebooks. After the platform setup the app was empty: prompts, review history, evaluation
datasets, evaluation runs and app settings existed only in our own workspace, and permission gaps
surfaced one failing cell at a time, each needing a round trip to the client's administrators.

**Decision.**
1. *Seed pack* (`platform/seed_pack.py`, `lighthouse platform seed export|import`, directory
   `seed/demo` committed with the code). Export reads an environment: every prompt version with
   commit message, tags and aliases (`@champion` looked up explicitly: Unity Catalog omits aliases
   in listings); evaluation datasets (current records) with their change log and a snapshot of
   every version (versions saved before migration 0008 are read once through Delta time travel);
   evaluation runs (MLflow params, metrics, tags) with case results; release decisions; app
   settings; optionally usage history. Names are stored with placeholders (catalog, prefix, app),
   people become `lighthouse-seed`, workspace hosts and IDs are removed; the export fails if any
   personal or workspace value remains. Import (notebook 00 step 4, after the bundle deploy and app
   grants) resolves the placeholders for the target, re-creates MLflow runs and rewrites every
   reference to the new run IDs, keeps prompt version numbers (versions deleted in the source are
   reproduced as gaps), and is idempotent (existing prompts, datasets, runs and rows by primary key
   are kept). Usage history is the source environment's and is imported only on request.
2. *Access check* (`platform/access_check.py`, `lighthouse platform access-check`, notebook 00
   step 0b) before anything is created: identity, catalog and schema privileges, SQL warehouse
   (`SELECT 1`), foundation models, Vector Search, Genie, managed MCP, Databricks Apps, Lakebase,
   MLflow experiment. Each result is OK, MISSING (with the exact request for the administrator,
   e.g. a `GRANT` statement) or UNKNOWN (verified when its step runs). The notebook stops while
   anything is MISSING.
3. *Hand-over zip* from a git commit (`scripts/build_handover.py`): code plus `seed/demo`, without
   LICENSE, the internal ledger, CI and local-only experiments; it refuses to build when the seed
   pack is not committed or contains an e-mail address.
4. App grants in notebook 00 use `--authoring` (the app registers prompt versions, reviews,
   publishes and edits datasets) and create the app's experiment when it does not exist yet.

**Consequences.** The demo state is reviewed in git like code: refresh it with
`lighthouse --profile databricks platform seed export --prefix <source prefix> --include-usage`
and commit. Imported decisions and approvals are labelled with the seed user, never with a person;
they are history from our workspace, and the client's own reviewers make the next decisions.
Traces stay in the source workspace (run pages show "traces unavailable"). Lakebase creation and the
`vector` extension remain a manual step (runbook A7). The seed pack is a first slice of the R15
lift-and-shift tools (prompts, datasets, runs, platform rows) and follows the same rules.


## ADR-025: One file for everything that differs per workspace (2026-12-01)

**Context.** The first run of the hand-over zip on the client workspace (2026-11-30) was slow because
the workspace host, app name, Lakebase project, experiment path, secret scope and model names had to
be found and changed by hand in profiles, the model catalog, `databricks.yml` and CLI defaults.
(`docs/spec-workspace-v2.md`, Track C, decision D-7.)

**Decision.**
1. `config/workspace.yaml` is the only place for per-workspace values: workspace host, app name,
   Lakebase project/branch/database, experiment path, secret scope and key **names** (never values),
   gateway base URL, the logical model to gateway route map, and the active implementation per
   service. The shipped file holds `<placeholders>` only (the repository is public); values are
   literal, with no `${VAR}` substitution, so a tool can report the exact value and line.
2. Profiles keep what makes an environment *kind* (local or databricks, gateway kind, defaults).
   A Databricks profile and the model catalog read the workspace file after loading
   (`config.load_profile`, `platform.model_catalog.load_model_catalog`): a filled value wins, a
   placeholder or a missing file leaves the profile as it was, a malformed file is a
   `ConfigurationError`. Local profiles never read it. This refines ADR-001 ("environment-specific
   values live in profiles"): per-**workspace** values now live in the workspace file.
3. A bundle cannot read arbitrary YAML, so `lighthouse platform workspace bundle-vars` writes the
   bundle's `variable-overrides.json` from the file (placeholders are omitted so the bundle keeps its
   default).
4. The setup doctor (`lighthouse platform doctor`, Track C) compares the file with the workspace it
   runs in and reports what differs, with `file:line` and the replacement.

**Consequences.** One file to edit per workspace instead of several. The gateway base URL is
carried in the file but the databricks profile still builds its Unity Gateway URL from
`DATABRICKS_HOST` until Kong becomes the only gateway (Track B, item B1). An environment variable
that sets a model service for a single run is overridden by a filled workspace file; fill the file
or leave it as placeholders, not both.


## ADR-026: Agent Registry; agents are opened from the Agents page (2026-12-01)

**Context.** The left panel listed the Claims Copilot (and its conversations) as an item of its own.
With every new agent the panel would grow by an item and a conversation list; it becomes
unmanageable once teams register their own agents. The platform also had no record of what an agent
is made of (prompt, model, judge, tools, guardrails, owner, use case) beyond code constants.

**Decision.**
1. **Agent Registry tables** in the marketplace schema (Alembic 0009): `agent` (identity, owner team,
   use case, risk tier, status, runtime, interface, published version, default flag),
   `agent_version` (prompt short name + alias, model or NULL for the app setting, judge model,
   evaluation spec, guardrails, status, the release decision that published it) and `agent_tool`
   (tool, purpose, backend kind, the workspace feature it needs, order). Keys are logical, as for the
   other platform tables: `agent.use_case_id` → `use_case`, `agent_version.model_key` /
   `judge_model_key` → `model_catalog`, `agent_version.release_decision_id` → `release_decision`.
2. **The Claims Copilot is the default entry.** The revision inserts it when missing and never
   overwrites an edited entry; the same definition lives in `platform/agent_registry.py`, and the app
   falls back to it (and says so) when the registry cannot be read.
3. **The Agents page is the way into agents.** The left panel lists places, not agents. Each agent
   opens at `#agents/<agent>` in the shared chat interface, with its own conversations in a panel next
   to the chat. Old `#chat/<id>` links open the default agent.
4. **Conversations belong to an agent:** `chat_session.agent_id` in both conversation stores (added
   in place, default `claims_copilot`); `GET /api/sessions?agent=` lists one agent's conversations;
   the chat refuses an agent that is not registered, not live or has no runtime in this app with the
   catalogued notice `agent_unavailable` (ADR-023).
5. An agent runs only where the app has its runtime (`RUNTIMES`); other registered agents are listed
   but cannot be opened. Registering agents from the UI, versioned agents with their own evaluations
   and release gate remain roadmap R6.

**Consequences.** One left-panel item whatever the number of agents. Apply 0009 with or before
deploying this code; until then the Agents page shows the built-in default entry with a note.
Agents are seed-pack tables (export/import with the demo state). The agent's model comes from the
app setting unless a version pins one.


## ADR-027: Databricks App without Docker, Kong or a gateway; feature switches (2026-12-08)

**Context.** The client workspace runs on a virtual desktop without Docker Desktop, so the local stack
(Kong, its Postgres, local MLflow, Ollama) cannot run there, and the client demo does not use an AI
gateway. The demo shows five things: prompt registry, evaluations, observability, Lakebase and
scorers. Everything else (agents, Genie, Vector Search, model catalog, gateway page) should be hidden
for now and come back later without rewriting code. Notebook runs on the client workspace failed on
configuration that belongs to the switched-off parts.

**Decision.**
1. **Direct serving endpoints.** New `gateway.kind: databricks_serving` and profile
   `databricks-serving` (extends `databricks`): the OpenAI-compatible client calls
   `<host>/serving-endpoints` with a serving endpoint name as `model`, authenticated by databricks-sdk.
   No Kong, no Unity Gateway. `request_tag_headers` already sends tags only to Unity Gateway, so none
   are sent; `platform.usage_source: none` (usage rows recorded by the app still feed the views;
   `gateway_confirmed` stays false). `gateway.py` is unchanged: the same client serves all three kinds.
   `workspace_host(profile)` replaces the `"/ai-gateway"` string split that derived the workspace host.
   The app's service principal gets `CAN_QUERY` through `serving_endpoint` app resources.
2. **Feature switches** (`config/features.yaml`, override `LIGHTHOUSE_FEATURES`, `lighthouse_poc/features.py`):
   one map reported by `/api/health`; the UI hides pages; the API answers routes of a switched-off
   feature with the catalogued notice `feature_disabled` (ADR-023). Nothing is deleted; the
   demo scope is on and the rest is off by default. Features that need infrastructure (Genie, Vector
   Search, the Unity Gateway usage sync job) are also left out of the bundle (`resources/optional/`).
3. **Lakebase stays visible** with chat off: `/api/health.lakebase` and an Observability tab show the
   connection, schema, pgvector and table counts (names and counts only).
4. **`workspace.yaml`**: `secrets.*`, `gateway.base_url` and `services` are optional (`not-used`); the
   doctor skips them and instead checks that each `model_routes` value is a serving endpoint.
   Notebooks use `notebook_profile()` (default `databricks-serving`).
5. Direct construction of `AppSettings` (tests, embedding) keeps every feature on; only `from_env`
   applies the shipped defaults.

**Consequences.** The five demo features run in one Databricks App. Cost shows app-recorded token usage
with the rate card; gateway-confirmed rows need Unity Gateway. Kong and Unity Gateway paths still work
(`local*`, `databricks` profiles). Documents: `docs/databricks-app-runbook.md`, `docs/feature-flags.md`,
`docs/required-config.md`. Not yet proven on a real client workspace.


## ADR-028: Access control: organizations, roles in config, one policy engine behind a port (2026-12-14)

**Context.** An enterprise runs one Lighthouse platform for several business units, each with its own
use cases, prompts, datasets, agents, budgets, admins and reviewers; a platform team runs them all.
Until now the app knew who pressed a button (`api/identity.py`) but not what that person may do, so
anyone who reached it could approve or publish. Sign-in has to work with the enterprise's identity
provider (Entra ID or Okta over OIDC) on the target AWS + Databricks + Kong architecture (app on
ECS/EKS, platform data in Aurora). Plan: `docs/spec-access-control.md` (items AC0-AC12).

**Decision.**
1. **One deployment = one enterprise with many organizations**; row-level isolation (`org_id` on
   every org-owned record, every named query filtered by the caller's orgs). A schema or catalog per
   org stays the enterprise option. Existing data belongs to the org **AgenticPlatform**
   (shown as **Platform Team** since revision 0028; the ID `agenticplatform` stays).
2. **Roles in config, bindings in data.** `config/access/roles.yaml` defines permissions and roles
   (superadmin and auditor at platform scope; org admin, developer, reviewer, viewer at org scope;
   `:own` permissions apply to owned or shared resources) and changes only by pull request. Who
   holds which role where is data (`role_binding`, `idp_group_mapping`, item AC2), changed in the app
   and audited. The catalog is validated on load.
3. **Fixed rules in code**, not configurable: deny by default; the author of a version never
   approves or publishes it (everyone, superadmins included); platform roles never approve or
   publish (superadmins manage, org admins and reviewers approve in their org); an org keeps one org
   admin and the platform one superadmin; nobody changes their own roles or grants what they could
   not do themselves; disabled principals and suspended orgs are denied; expired or revoked bindings
   do not count.
4. **One policy engine behind a port** (`access.policy.PolicyEngine`; `RbacPolicyEngine` is pure, no
   I/O, clock passed in). OPA or Cedar can replace it. `access.authorizer.Authorizer` is the one
   enforcement entry for the API and the CLI; bindings come through `BindingSource` and decisions go
   to `AuditSink` (logging now, the `access_audit` table in AC2). Denials are always audited;
   allowed privileged actions (grants, org changes, approvals, publishing, error details) too.
5. **Rollout by profile:** `access.mode: off | audit | enforce` (default `off`). `audit` evaluates
   every check and logs "would deny" without blocking, so demo flows can be checked before AC5
   switches to `enforce`.
6. **Identity is keyed on issuer + subject** from the identity provider, never on e-mail (AC3).

**Consequences.** The role matrix is a table-driven test (`tests/test_access_core.py`) that must
agree with the spec. Logs carry principal and org IDs, never e-mail addresses or tokens. Until AC2,
bindings are in memory and access stays `off` in every shipped profile.

## ADR-029: Developers approve; self-approval is an organization setting (2026-12-14)

**Context.** ADR-028 made separation of duties a fixed rule: the author of a prompt version never
approves or publishes it, and only reviewers and org admins approve. After checking the access-control
package locally, the Lead found this slows experiments and application development: on most use
cases the developer is the only person working on the prompt, and a second approver is not available
at every step. Production work, and some clients, still need two people.

**Decision.** (spec `docs/spec-access-control.md`, AC-D11, item AC13)
1. **Developers approve, reject and publish** in their organization (`config/access/roles.yaml`). The
   reviewer role stays for people who review without building (claims subject-matter experts,
   compliance). Developers are not given the reviewer role in code: roles stay in configuration
   (AC-D5).
2. **Self-approval is an organization setting**, `organization.self_approval` (`allowed` | `blocked`,
   revision 0011; existing organizations and new ones start `allowed`). Org admins and superadmins
   change it on *Access & roles → Settings*; the change is audited (`org.settings.manage`).
3. With `allowed` the author may approve and publish; the decision is **recorded as self-approved**
   (`self_approved` on the approval record, version tag `lighthouse_approval_self_approved`, author =
   reviewer on `release_decision`) and marked on Review & Publish. With `blocked`, ADR-028 rule 2
   applies unchanged (refused in the API and the CLI, `separation_of_duties` notice).
4. The **evidence gate is unchanged** either way: an approval is bound to a finished evaluation run
   that passes every check (ADR-009). Platform roles still never approve (ADR-028).
5. People who may approve see **"Waiting for your review"** first on Home and a count on Review &
   Publish; the review queue marks per item whether the signed-in person may decide it (`can_decide`)
   and whether it is theirs (`yours`). The viewer role stays read-only.

**Consequences.** The engine reads the setting from the resource (`Resource.self_approval`), so it
stays pure. The KPI "self-approvals recorded" is reported for allowed organizations and must stay 0
in blocked ones. Organizations doing production work should switch to `blocked`; the runbook says so.
Replaces rule 2 of ADR-028 as "fixed".


## ADR-030: Use cases are experiments; declarative scorers in a file store; the studio is an agent (2026-12-15)

**Context.** Developers could evaluate a prompt only after learning our formats (evaluation spec YAML,
rubric criterion types, judge guidelines, golden JSONL). Those files live in git, and every
evaluation ran every scorer its spec listed. The Lead wants:
- a use case to be what an MLflow experiment already is;
- developers to build their own scorers and golden datasets with an AI guide;
- evaluations to run only what the developer chose.

Plan: `docs/spec-use-case-studio.md`, items US0-US12; it replaces roadmap items R2, R3 and R11.

**Decision.**
1. **A use case is an MLflow experiment** (one to one). The `use_case` table only adds organization,
   owner, label, variables, output fields and gate settings. Experiments not created through the platform belong
   to AgenticPlatform and are shown only to superadmins and AgenticPlatform org admins, who can label
   them and assign them to an organization.
2. **Built-in hard gates are code** and every organization gets them. **Custom scorers are
   declarative files**: rubric criteria and LLM judges in format `lighthouse.scorer/v1`. No Python is
   uploaded. Python scorers come in a later phase, written by the studio, approved, and run only in
   evaluation jobs.
3. **Scorer files are kept in a `ScorerStore` port**: a local folder, S3 or a Unity Catalog volume,
   outside git and the wheel. They are immutable per version, and their references and review status
   are in platform tables. Approved versions are also registered in the experiment so MLflow can run
   and show them; our tables are the source of truth (ADR-021).
4. **Scorer versions are reviewed like prompt versions** (approve, reject, the organization's
   self-approval setting, ADR-029). AI-drafted versions are labelled as such and never approved
   automatically.
5. **Dataset versions stay ours** (v1 on the first save, the next version on each change; revisions
   0007/0008). An **evaluation configuration** pins one dataset version, chosen scorer versions,
   prompts and models; runs use only that selection plus the built-in gates.
6. **The studio is an agent built on the platform**: its own prompts in the registry, its own golden
   set and evaluation configuration, and tracked model calls. Each draft is checked against the schema,
   with a repair loop. Locally it uses `medium`; Databricks models are used only in a small
   finalisation run, with the Lead's OK.

**Consequences.**
- New use cases, scorers and datasets need no pull request.
- `config/evals/*.yaml` becomes an import and seed format.
- The coupling map gains the `ScorerStore` port (1.10.0).
- Scorer files are not code and cannot run code, so the platform executes no developer-supplied
  Python in this phase.
- Registering the studio in the Agent Registry waits for the Agent Registry work in progress (US11).
- **MLflow shows the whole use case (X-20).** Its experiment has the prompt, the golden set and the LLM judges in their
  tabs, and every check by name in its description. Rule-based checks are not registered in MLflow: it would keep them as
  Python code, and one such entry makes a server refuse to list any judge. All of it is a copy; a step that fails is
  reported as skipped and stops nothing.

## ADR-031: Agents are created, edited and deleted in the Agent Registry Marketplace; versions are history (2026-12-15)

**Context.** The Agent Registry (ADR-026) held the Claims Copilot, and agents could be added only as
`agent:` blocks in `config/evals/*.yaml` written by revision 0016 or `lighthouse platform agents sync`. Teams
want to register and maintain their agents from the app, with the same governance as prompts: who owns an
agent, which prompt it runs, how risky it is, and what each version was made of.

**Decision.**
1. **A new tab, Agent Registry** (feature `agent_marketplace`), lists every agent with the one prompt it
   runs, in a list view (default) or as tiles. The earlier Agents page is renamed *Agent Registry Old*, hidden from the
   left panel and given its own switch (`agents_old`): nothing depends on it. The Agent Registry is the way
   into every agent: **View → Open agent** opens the chat (feature `agents`), and Home's *Live agents* and the
   chat read the Agent Registry's list. The list reads only the registry tables; each agent's prompt is read from the
   Prompt Registry on its own call with a time limit (`LIGHTHOUSE_PROMPT_LOOKUP_TIMEOUT`), so a slow MLflow
   never blocks the page.
2. **Agents are created, edited and deleted on that tab** (`agent.create`, `agent.edit` on the agent itself:
   developers for their own agents, org admins for their organization's). The agent ID is generated
   (`agt_` + 10 letters and digits) and never changes. The owner team is the signed-in person's active
   organization, and the agent belongs to that organization (ADR-028).
3. **The form's choices are configuration, not code.** Types and risk tiers, with how to choose a tier, come
   from `config/agent_options.yaml`; models and judge models from the model catalog; evaluation specs from
   `config/evals`; prompts from the Prompt Registry. Agent statuses keep fixed codes, because the registry's
   rule for "runs in this app" uses them.
4. **An agent and its prompt are one to one.** A prompt another agent runs cannot be chosen. The agent runs
   the prompt's published alias (`@champion`, ADR-010). Choosing a prompt fills its guardrails from the
   evaluation spec that tests it (hard gates and judge guidelines); the person may edit them.
5. **A registered version is never rewritten.** The agent's own fields (name, status, risk tier, …) change in
   place. Changing what a version is made of (prompt, model, judge, spec, guardrails, tools, notes) needs a
   higher version number, so runs and conversations keep pointing at what they used.
6. **Deleting removes the agent with its versions and tools.** The default agent (Claims Copilot) cannot be
   deleted, only retired. Writes are ordered for warehouses without transactions (versions and tools before
   the agent row; on delete the agent row first) and run in one transaction where the dialect has them.

**Consequences.**
- New agents need no pull request. `config/evals` `agent:` blocks remain a seed format: `platform agents
  sync` sets a configured agent's fields back to its file, and registers a deleted one again.
- Deleting loses an agent's version history; retiring keeps it. The confirmation says so.
- Revision 0016 is data only. The coupling map moves to 1.11.0 (no new vendor construct).
- The Use case studio is registered as two agents, one for each of its prompts (US11, 2026-12-15), from `agent:`
  blocks in its evaluation specs. A runtime names the interface it opens in: `chat`, or `use_case` for the studio,
  which opens on the Use cases page. Only `chat` agents are accepted by the chat API.

## ADR-032: Logical model names name no use case (2026-12-16)

**Context.** The names `claims-small`, `claims-medium`, `claims-judge` and others came from the first use case. Lighthouse is a
platform for any life or medical insurance use case, and developers of an underwriting use case picked a "claims" model.

**Decision.** The names say what a model is for: `small`, `medium`, `judge`, `judge-alt`, `alt-qwen-next`, `alt-llama`. The same
names are used in the profiles, the model catalog and prices, Kong (`/ai/<name>`) and the MLflow AI Gateway (`kong-<name>`).

**Consequences.**
- Revision 0017 renames stored rows, so prices, costs and quality history stay connected. It changes data only.
- Old names in workspace files, saved evaluation configurations, commands and request tags of earlier calls are read as the
  new ones (`lighthouse_poc/model_names.py`). Nothing writes them any more.
- MLflow runs keep the model name they were logged with: run parameters cannot be changed.
- The three claims evaluation specs name a model in a comment, which is part of their fingerprint: runs that were not approved
  yet have to be repeated. The same goes for runs of an evaluation configuration saved with an old name.

## ADR-033: A use case can have several prompts (2026-12-16)

**Context.** A use case is an MLflow experiment (ADR-030), but each evaluation spec had an experiment of its own, so a use case
had exactly one prompt. The Use case studio, which has two, appeared as two use cases. MLflow links many prompts to one
experiment, and one prompt to several experiments (prompt tag `_mlflow_experiment_ids`).

**Decision.** An evaluation spec still scores one prompt: its golden set, gates, rubric and judges. The optional key `use_case:`
names the use case it belongs to; without it the spec's own name is the use case, as before. Specs with the same `use_case:`
share one experiment, `<base>-<use case>`, and one row on the Use cases page. The studio's two prompts are the first example
(`use_case_studio`).

**Consequences.**
- Scorers, datasets, evaluation configurations and organization ownership stay with the spec. `use_case:` is not part of its
  fingerprint: naming a use case does not invalidate runs or approvals.
- In a shared experiment the registered judges carry the name of their spec, and the description has a line per prompt.
- `lighthouse platform experiments sync` gives the use case the newest experiment its specs had before, with its runs, and
  links the other prompts and golden sets to it. The other experiments stay readable; MLflow cannot move runs.
- On Databricks a golden set belongs to one experiment, so it may be reported as skipped; everything else uses the same calls.
- Revision 0018 gives the studio's two agents the shared use case. Studio calls are recorded under `use_case_studio`; earlier
  calls keep the name they were recorded with.
- A use case created in the app still has one prompt of its own. Several there need the inputs and output fields per prompt
  in the table, which is a separate item.

## ADR-034: Prompt versions and whole prompts can be deleted; their history stays (2026-12-16)

*Superseded by ADR-037 (2026-12-17): prompts and agents are retired, never deleted.*

**Context.** People asked to edit and delete prompts in the Prompt Registry, and old prompts should not pile up. Versions
are immutable and approvals are bound to the exact text that was evaluated (ADR-009), so changing a version in place would
break that evidence.

**Decision.** *Edit prompt* opens a version's text and saving registers the next version, pending review (the former *New
version*). *Delete* lets the person tick one, several or all versions:
- **Some versions** (`prompt.version.delete`): refused, nothing changed, while one of them is published (has an alias), is
  pinned by a saved configuration that is not archived, or has an evaluation queued or running.
- **All versions = the whole prompt** (`prompt.delete`), also its only or published version: refused while the app itself
  needs it (the profile's prompt, the use case studio's two prompts), an agent runs it, a saved configuration uses it, or an
  evaluation of it is queued or running. Its aliases go first, then every version, then the prompt.

Each refusal names every reason and what to do first. Both permissions belong to org admins (any prompt of their
organization) and developers (their own prompts and those shared with them); the list and the prompt page show *Edit* and
*Delete* only to people the same rules allow on that prompt. Pages show who created each prompt: its owner in the
organization, else the name recorded on its first version.

**Consequences.**
- Evaluation runs, case results, release decisions, usage and cost rows are kept, so audits and cost reports still add up.
  A deleted version is recorded on its prompt (tag `lighthouse_deleted_v<n>`: who, when); a page that links to a deleted
  version or prompt says so.
- The prompt's ownership row stays with the history (so a deleted prompt's runs stay with its organization). A prompt created
  again under the same name belongs to its new creator (`AccessStore.reown_resource`).
- Version numbers are not reused; a seed export reproduces a deleted version as a gap.

## ADR-035: The web UI follows the client's brand guidelines and WCAG 2.1 AA (2026-12-17)

**Context.** The platform is shown to a client with its own brand guidelines, which also ask for WCAG 2.1 AA. The UI had its own
palette, a font loaded from a font host, and 113 places below the required contrast.

**Decision.** The rules live in `docs/brand-guidelines.md`, in our own words; the client's document, logos and pictures stay out of
this public repository. Colours, type and focus are tokens in `web/src/index.css`; components hold no colour values. The font is part
of the app's build. `tests/test_brand_rules.py` computes the contrast of every token pair in both themes and refuses colours, small
text and gradients of a component's own.

**Consequences.**
- Another client's brand is a change of the tokens, not of the components.
- Where the guidelines are silent the rule is ours: the dark theme, dense tables, and dark red for errors (the client's red is an
  illustration colour; their brand team is asked).
- The app makes no request to a font host, so it also works in a closed network.

## ADR-036: The product is shown as Nebula; internal names stay lighthouse (2026-12-17)

**Context.** The Lead's management named the platform Nebula for demonstrations. *lighthouse* is in about 3,000 places: the command, the
package, environment variables, request headers, database and MLflow tags.

**Decision.** What people read says Nebula, from one place (`web/src/brand.tsx`), with its own mark. Internal names stay, because renaming them
would break deployed settings, recorded tags and the prompts' history without anyone seeing a benefit. Notes in MLflow experiments are
signed with the new name; notes signed with the old one are still recognised as ours and updated.

**Consequences.**
- Another name is one line and one drawing.
- The first mark (two orbits) was replaced by a star in a sweep of light on 2026-12-17 (X-32), the Lead's choice.
- Name and mark are for demonstrations until the client's brand team approves them (`docs/brand-guidelines.md`, section 1).

## ADR-037: Agents, prompts and use cases are retired, never deleted; their main tables keep SCD2 history (2026-12-17)

**Context.** Deleting an agent or a prompt (ADR-031, ADR-034) removed it from the registry, so a past evaluation, decision or
conversation could point at something that no longer existed, and nothing recorded when it stopped being used. People asked
to keep everything and only mark it as no longer active.

**Decision.** *Delete* becomes **Retire** on the Agent Registry and the Prompt Registry (same roles: `agent.edit`, and
`prompt.version.retire` / `prompt.retire`, which replace `prompt.version.delete` / `prompt.delete`). Retired is final: a retired
agent or prompt is never edited, run, evaluated, published or restored.
- **Main tables are SCD2** (revision 0019): `agent` and `org_resource` (the prompt's organization and owner) get `is_active`,
  `retired_at`, `retired_by`, `valid_from`, `valid_to`, `is_current` next to `created_at` / `updated_at` (`org_resource` also
  `status` and `updated_at`); the primary keys add `valid_from`. Every change, retiring included, copies the current row with
  its new values and closes the old one in one statement (`platform/scd2.py`), so a reader filtering `is_current` sees one row
  at every moment, also on Databricks without transactions. No new table; nothing is deleted.
- **Agents:** *Retire* sets `status = retired`, `is_active = FALSE`, `retired_at`, `retired_by`. The default agent is never
  retired. A retired agent frees its prompt for another agent. The edit form no longer offers the status *retired*.
- **Prompts:** *Retire* takes one, several or all remaining versions; all of them retires the prompt (its main row gets
  `status = retired`). A retired version gets the tag `lighthouse_retired` (who, when) and the status *retired*; retiring the
  published version removes `@champion`. Refused, nothing changed: while a live agent runs the prompt (retire or move the
  agent first), a saved configuration pins it, an evaluation runs, or the app itself needs it.
- **Use cases** (revision 0021): the main table `use_case` is SCD2 too (same columns; it never had a primary key, none
  is added). *Edit* opens a use case made in the app at its first step (`usecase.edit`); one of `config/evals` is changed
  in its file, so its Edit is disabled with that reason. *Retire* (`usecase.retire`: org admins, developers their own)
  is refused while an agent that is not retired serves it, one of its prompts is not retired, an evaluation runs, or the
  app needs it (`use_case_studio`); a use case of `config/evals` gets its first row when it is retired. Nothing under a
  retired use case changes any more (one middleware refuses writes under `/api/usecases/<name>/`), and it gets no new
  prompts. Retiring follows the order agent → prompt → use case.
- **Who is a person's e-mail** (ADR-040): `retired_by`, `created_by` and `updated_by` of agents, prompts, use cases and
  prompt releases hold the signed-in person's e-mail, not their sign-in ID (`api/person.py`; without an e-mail the display
  name, without sign-in the forwarded user or the machine's login name). Ownership and separation-of-duties checks keep
  using the principal ID.
- **Filters:** the Agent Registry filters *All / Live / Retired*, the Prompt Registry *All / Published / Retired*, Use
  cases *All / Active / Retired*.

**Consequences.**
- Evaluation runs, decisions, usage, conversations and agent versions keep pointing at something that still exists.
- `lighthouse platform agents sync` never brings a retired agent back (it changes only rows that are not retired).
- Seed packs exported before 0019 import with the SCD2 columns filled (`valid_from = created_at`, current, active).
- Prompts deleted before this change stay listed as deleted (`lighthouse_deleted_v<n>`).
- Not yet run on a Databricks workspace: the key change (`DROP CONSTRAINT` / `ADD CONSTRAINT ... PRIMARY KEY`) is tested
  on Postgres only.

## ADR-038: prompt_release holds the published prompt each agent runs and the one before it (2026-12-17)

**Context.** The architecture page planned a table that hands the approved prompt to the application on publish, so
the application can run it (and fall back to the previous version) without asking the Prompt Registry. Until now
agents loaded `@champion` from the registry on start.

**Decision.** Revision 0020 creates `<mkt>.prompt_release` the way every platform table is created: an Alembic
revision (`CREATE TABLE IF NOT EXISTS`, translated per dialect) applied by `lighthouse platform db upgrade`,
`scripts/setup_local.py` and notebook 02. Columns: `agent_id`, `prompt_name`, `slot` (`current` | `previous`),
`prompt_version`, `template`, `model_key`, `release_decision_id`, `published_at`, and the SCD2 and retire columns of
ADR-037 (`created_by`, `created_at`, `updated_at`, `is_active`, `retired_at`, `retired_by`, `valid_from`, `valid_to`,
`is_current`). Key `(agent_id, prompt_name, slot, valid_from)`. The references to `agent`, `model_catalog` and
`release_decision` are documented in column comments, not declared: those keys are SCD2 too.
- **Written** (`platform/prompt_release.py`): on publish, to every agent that is not retired and runs the prompt
  (`current` moves to `previous`); when an agent is created or edited (its other prompts' releases end); retired with
  the agent or the prompt. `lighthouse platform releases sync` gives every agent its published prompt (re-runnable;
  local setup runs it after the prompts). `model_key` is the approval's model, read from `release_decision`.
- A failed release write is logged and reported (`"release": "failed"` in the answer); it never undoes the publish,
  edit or retirement. The next publish or sync writes it again.

**Consequences.**
- Agents can read their prompt from the table later; today they still load `@champion` (no runtime change yet).
- `lighthouse promote` (CLI) does not write releases itself; run `lighthouse platform releases sync` after it.
- Not yet run on a Databricks workspace (Postgres and offline SQL only).

## ADR-039: Nebula writes agents and their keys to the AI gateway; the gateway applies them by itself (2026-12-17)

**Context.** Agents were unknown to Kong: every call used one shared key, and Kong was configured by hand, so it could
drift from the Agent Registry. People should configure agents in one place, and agents must keep working when Nebula
is down (`docs/spec-ai-gateway.md`).

**Decision.** A `GatewayAdmin` port (`platform/gateway_admin.py`; `gateway.admin` in the profile: `kong` or `none`)
and a sync service (`platform/gateway_agents.py`, table `gateway_agent`, revision 0022).
- **The registry is the source of truth.** Creating, editing or retiring an agent writes Kong at once. A failed write
  never undoes the save: the agent shows *failed* and the next check tries again. The app compares both sides every
  `check_seconds` (60) and repairs Kong; `lighthouse platform gateway sync` does it once.
- **Only our own objects.** Each has the tags `managed-by:nebula` and `nebula-env:<environment>`. Deployments that share
  a gateway need different `gateway.admin.environment` values, or they would remove each other's agents.
- **Nothing changes when the registry cannot be read.** Kong is listed before the registry is read, so an agent created
  during a check is never taken for a leftover.
- **Keys** are created by a person with `agent.edit` on the agent, shown once and kept only in Kong. The table holds the
  key's ID. Replacing adds the new key first and then removes the old ones. Retiring removes the agent and its keys.

**Usage (item B3, revision 0023).** Kong appends one JSON line per call to a file (`file-log`); the app reads it every
`platform.usage_collect_seconds` (15), and `lighthouse platform usage sync` reads it once (`platform.usage_source:
kong_log`, `platform/kong_usage.py`). Kong never waits for Nebula: calls made while Nebula is down arrive afterwards.
- **Who called comes from the key**, through the tags on Kong's consumer. Headers attribute only the platform's own
  calls (`X-Lighthouse-Tags`). The prompt (`X-Nebula-Prompt: <name>@<version>`) is stored as the agent reports it.
- **No credentials in the log.** `kong/kong.yaml` removes the key, authorization and cookie headers and the query
  string, and no longer accepts a key in the URL. Prompt and answer text were never in it.

**Model aliases (item AG4, revision 0024).** Agents call an alias (`small`); the platform team chooses the model behind it.
- **Only the model's name is changed** on the route's `ai-proxy` plugin. Provider, address and credentials stay in Kong.
  This is the one Kong object Nebula changes without having created it. The choices are `gateway.admin.models` in the
  profile, changed by pull request. Every change is a new row in `gateway_model` (who, when, from, to).
- **A judge's model is fixed.** Evaluations send its name and Kong refuses any other. `judge-alt` got a route of its own,
  because it shared `medium`'s and would have stopped working when `medium` moved.
- **Who.** A new permission, `gateway.model.manage`, held by the platform superadmin: all organizations share the aliases.
- **Which agent may call which alias** is stored in `gateway_agent.allowed_models` (empty: all) and enforced with Kong's
  `acl` plugin, which refuses the group `nebula-blocked:<alias>`. A refuse list leaves every other consumer of the same
  Kong alone; an allow list would have locked them out.

**Stop and resume (item AG7, revision 0025).** An administrator (`org.settings.manage`) stops an agent's model calls with
an optional reason; only an administrator resumes it. The agent keeps its entry, key and model choice.
- The stop is stored on `gateway_agent` first, then Kong refuses the agent on every alias with the same access list as
  above, before a model is reached. A new key, an edit or a wider model choice does not undo it. An agent that is
  *paused* in the registry is refused the same way.
- If Kong does not answer, the stop is not active yet: the page says that calls may still go through, and the regular
  check writes it.
- Agents that run inside the app (chat, studio) use the platform's key, so the app refuses them itself.
- Budgets (AG5) will use this stop.

**Rejected.** Kong asking Nebula before each call: it would stop every agent when Nebula stops.

**Consequences.**
- Open-source Kong has no sign-in on its Admin API and stores keys readable in its database: keep both reachable from
  the platform only. The paid edition's token and workspace settings exist (`token_env`, `workspace`), tested with a
  stand-in only.
- An agent may call every alias until someone limits it. A stop covers the aliases in the profile: a route Nebula does not
  know stays open to the agent's key. Calls already running finish.
- If the platform's database cannot be read, the app does not know of a stop and lets its own agents answer (logged as
  `gateway_stop_not_checked`); Kong keeps refusing the others.
- Kong allows one `acl` plugin per route. A route that already has one from another team is left alone, and an agent that
  should be blocked there shows *failed*.
- Refused calls count as errors of the agent and of the alias, so an agent that keeps trying raises the error rate.
- Published prompts were evaluated with the model the alias had then; the page asks for a new evaluation, nothing
  enforces it. Prices are kept per alias, so costs are wrong after a change until the rate card follows.
- A key added to one of our agents by hand in Kong is not noticed. A key deleted in Kong is reported as missing and
  cannot be brought back; a person creates a new one.
- The platform's own calls still use the shared key.
- One process should read the log at a time: two reading at the same moment could store a call twice. Lines not yet read
  when the file is rotated are lost; rotate rarely, or run the sync first. Kong's file is not rotated for you.
- Refused calls without a valid key are in Kong's log only: there is no agent to charge them to.
- Off on the Databricks profiles; the regular check would also keep a SQL warehouse awake.
## ADR-040: Every model can have an alias, kept in the table model_alias and in config/model_aliases.yaml (2026-12-17)

> Superseded by ADR-041: the page, the alias and its table are removed. What it decided about names in the records (a
> person's e-mail in `created_by`, `updated_by` and `retired_by`) stays.

**Context.** People asked to choose models by a stable name, so that replacing a model does not change agents,
settings or evaluations, and to edit that name in the app. The model list itself is governed by
`config/model_catalog.yaml` and the rate card by `config/model_pricing.yaml` (CLAUDE.md), synced into tables.

**Decision.** A new page **Model catalog** (Operate, below Model Management; feature `model_catalog`) lists every model
with its role, status, gateway route, price and calls (read-only, from the catalog and rate card) and its **alias,
display name and description**, which org admins and the platform superadmin edit (`model.alias.edit`; the page needs
`model.catalog.view`: superadmin, auditor, org admins, developers). They live in a new table `<mkt>.model_alias`
(revision 0026), SCD2 like `agent` (ADR-037): every save adds a version with who and when; the page shows the current
one and the history.
- **Kept in step with a file:** a save writes the table and then `config/model_aliases.yaml`; an edit of the file is
  applied by `lighthouse platform models sync` (local setup) and notebook 02. The newest change is in both places. A
  deployed app cannot write the file: the table still changes, the page says so, and `lighthouse platform models
  aliases export` writes the file for Git. A model the file no longer lists loses its alias (a new version).
- **Used at run time:** `Profile.model` resolves an alias to its model (a resolver the app and the CLI register, reading
  the table), so agents, the Playground, evaluations, chat and `lighthouse eval --model <alias>` accept it. The agent
  form offers models by alias; an agent that stored the key keeps working, and alias or key count as the same model.
  Records of what ran (calls, usage, runs, decisions) keep the model key.
- Rules for an alias (`rules.pattern` in the file): lower case, unique, never another model's key.
- **Who changed it is the person's e-mail** (their login, not the sign-in label): it goes into `created_by` and
  `updated_by` of the table, so History shows it for every version; without an e-mail the display name, without
  sign-in the user the host forwards, else the machine's login name. The file is committed to the repository, which
  holds no e-mails (CLAUDE.md), so `updated_by` and `updated_at` are written to it only where `rules.write_changed_by`
  is true (a deployment whose copy stays private). Sync records a hand edit of the values as `config sync`, and keeps
  a new name found in the file (a change made in another copy of the app).

**Consequences.**
- Replacing a model: give the new model the alias in the app (or the file); nothing that uses the alias changes.
- The YAML sync of the catalog never touches aliases; aliases never change the catalog's record hash.
- Not yet run on a Databricks workspace (Postgres and offline SQL only).

## ADR-041: Models are added and edited in Model Management, Catalog (2026-12-17)

**Context.** The model list and the prices changed only through a pull request. An administrator needs to add a model and
change one in the app. ADR-040 answered with a page of its own and a second name per model (alias), which is not what was
asked: a model already has a name, and *alias* already means the route agents call in the AI Gateway.

**Decision.** The **Catalog** tab gets **Add model** and **Edit**: name (fixed once saved), provider model, type, use, status,
provider, family, gateway route, price and notes.
- `config/model_catalog.yaml` and `config/model_pricing.yaml` give a new environment its first models. A model saved in the
  app is a new version of its `model_catalog` row with `edited_by` (revision 0029), and `lighthouse platform models sync`
  leaves it alone from then on; the same holds for a price.
- The gateway route is part of the model, so a model added in the app can be called at once. `profile.models` follows the
  table (`platform/live.py`): within 15 s in every copy of the app and in evaluation jobs, without a restart.
- A judge must name its model in Kong, so a judge never changes unnoticed. A default model cannot be retired.
- **Retire** (X-42) asks for confirmation and sets the status `retired`: the model is no longer offered or accepted for agents,
  evaluations and the Playground. A default model, and one an agent still uses, is refused with the reason. Unlike agents and
  prompts, retiring a model is not final: an administrator can edit it and change the status.
- A price counts from the day it is saved. Earlier calls keep the price they had.
- Models are shared by all organizations: `model.catalog.edit` counts in Platform Team only (superadmin and its organization
  admins). Every save is in the access audit.
- The page **Model catalog**, the alias, `config/model_aliases.yaml` and the table `model_alias` are removed. An agent that
  stored an alias gets the model's name back in the same revision.

**Consequences.**
- Adding a model does not create its route in Kong: the gateway's team does, because the route holds the provider's credentials.
- If the tables cannot be read, models stay as last read, or as in the files after a restart.
- Notebooks that build the workspace read the files, not what was edited in the app.
- Not run on Databricks. There, the app reads the tables in the background every 10 minutes, so another copy of the app sees a
  change later; the copy that saved it sees it at once.

## ADR-042: The Kong connection is configured in Nebula (2026-12-17)

**Context.** The addresses of Kong, the platform's key and the Admin API came from the profile and environment variables. In a
client environment the gateway is another one, and an administrator must be able to enter and change it without a release.

**Decision.** *AI Gateway → Configure connection* asks for everything Nebula needs: address for model calls, key and its header,
Admin API address, token and workspace, environment name and the models an alias may use. It shows what is in force and lists
what to ask the Kong team for.
- Table `gateway_connection` (revision 0030) holds at most one row. Without a row the deployment's settings count, and the page
  can go back to them.
- `profile.gateway` follows the table (`LiveGateway`, `platform/live.py`): chat, judges, evaluation jobs and the agents' check use
  a saved connection within 15 s (Postgres), without a restart.
- **Secrets:** key and token are encrypted with `LIGHTHOUSE_SECRETS_KEY` from the deployment's secret store, never returned, logged
  or kept in the browser. Without that variable no secret can be stored. A stored secret that cannot be read stops the calls; the
  deployment's key is not used in its place.
- **A key belongs to the host it was entered for.** Another host needs the key again, so nobody can send a stored key elsewhere.
- **Nothing is saved that does not work.** `platform/gateway_probe.py` checks the address, the key, the routes, the Admin API, its
  database and its permissions, and that a new key works at the address for model calls. It calls no model. It creates a consumer
  for a few seconds and removes it. Missing routes are warnings, because the Kong team may add them later.
- Every Nebula on one Kong needs its own environment name. A name that another Nebula uses there is refused, because the regular
  check would remove its agents.
- Link-local addresses (cloud metadata) are refused, redirects are not followed and answers are not shown.
- `gateway.connection.manage` counts in Platform Team only (superadmin and its organization admins), because every organization
  uses the same gateway. Every save is in the access audit.

**Consequences.**
- In another Kong every agent needs a new key. Agents and keys in the Kong used before stay there until its team removes them.
- Tested with open-source Kong 3.9.3. Not tested: paid Kong (token, workspace), several Kong nodes, a private certificate authority.
- Konnect and a Kong without a database are not supported for agents and keys; model calls through them work with the management
  switched off.
- Unity Gateway and direct serving have no connection to enter: the workspace identity is used.

## ADR-043: Prompts belong to people and are shared (2026-12-17)

**Context.** Everybody in an organization saw every prompt, and nobody owned the prompts that a script had registered. People
want to work on their own prompts and decide who else sees them.

**Decision.** A person sees the prompts they own and the ones shared with them. Organization admins, reviewers and the platform
roles see every prompt (`prompt.view.all`), because they review and administer.
- **Can view:** read the versions, try them in the Playground, clone. **Can edit:** also add versions, evaluate, and review where
  the role and the self-approval setting allow. Retiring, sharing and changing the owner stay with the owner and administrators. A
  share never gives more than the person's role.
- **Inside the organization** a prompt is shared with a person or with everyone. **Outside** it is shared with one person by exact
  e-mail, always *Can view*; the API refuses anything else. That person gets the text and versions, never runs, reviews, tags or
  the people who registered a version, and cannot run the prompt in its own organization.
- **Clone** creates a use case and a prompt of the person's own in their active organization, because a prompt is tested by its use
  case. The golden dataset can come along inside the organization only; records never leave it, and neither do the field descriptions (X-45): outside, only the text and the names of the
  inputs and output fields are copied. Prompt scorers are not copied.
- Table `resource_share` (revision 0033): a share that ends keeps its row. A share given inside ends with the membership. Shares,
  ends and new owners are in the access audit.
- One place decides: `access/sharing.py` gives the level, the policy engine applies it, and lists filter with the same object.
  A prompt that is not shared and one that does not exist get the same answer.
- Prompts without an owner are seen by administrators and reviewers only. `lighthouse platform prompts assign-owner --email` gives
  them to a person; the local setup gives them to the `ap-developer` persona. Administrators can change the owner in *Share*.

**Consequences.**
- Use cases, golden datasets and prompt scorers stay visible to the whole organization; a use case or agent whose prompt is hidden
  says so.
- MLflow's own pages are not restricted: whoever opens MLflow directly sees every prompt there.
- In the modes `off` and `audit` nothing is hidden.
- A prompt made of chat messages stays one when edited or cloned; before, an edit saved the messages as plain text.
- Not run on Databricks.

### Addition to ADR-037: ask first, and say what depends on it (X-46, 2026-12-18)

Retiring, archiving, deleting and revoking always ask, with the answer of `GET <thing>/impact`. That route runs the checks of the action
itself (`check=True`, or the same function), so the dialog and the action cannot disagree; the server still checks again when the action
runs. New refusal: an approved prompt scorer version that a saved configuration chose is not retired, because the configuration could no
longer run (`refuse_while.scorer` in `config/lifecycle.yaml`). Retiring a model does not stop for configurations, which may belong to
other organizations: it says how many will no longer run, without naming them.

## ADR-044: People belong to one organization and can be added before their first sign-in (2026-12-18)

**Context.** A person appeared on *Access & roles* only after their first sign-in, so onboarding several people meant waiting for each
of them. Roles could be granted in any organization, so editing a person could put them in a second organization by accident, and
identity-provider groups could do the same. The platform had one way to stop someone (disable) and no place for superadmins and
auditors (docs/spec-user-org-management.md, UM-D1, UM-D2, UM-D10; item UM2).

**Decision.**
- **One home organization** (`principal.home_org_id`, now also for people). It is set when the person is added and no form or request
  body carries an organization (`extra="forbid"`). Changing it is a separate superadmin action (UM4). People who held roles in two
  organizations before keep them (revision 0035 sets their home: Platform Team when they have a role there, else their oldest role's).
- **Added before the first sign-in.** *Add person* creates the person `invited`, with their roles. At the first sign-in the identity is
  linked by e-mail, **only when the identity provider vouches for the address**: `email_verified` in OIDC, the Databricks Apps headers,
  a signed ALB token, the dev personas. Otherwise the sign-in is refused (`email_not_verified`) and a just-in-time principal claims no
  address, so nobody takes over an invitation or a future one.
- **E-mail addresses are unique** across the platform, compared as `email_key` (NFKC, trimmed, lower case): unique index on Postgres;
  on Unity Catalog the store reads again after writing and takes a losing row back. An address of another organization's person is
  refused (`person_in_other_org`); only superadmins are told which organization.
- **Who manages whom** (UM-D6): an organization's org admins; superadmins where it has no active org admin, and suspending always.
  Org admins never see or give platform roles; superadmins add superadmins and auditors (*Platform roles*).
- **Statuses** `invited`, `active`, `suspended` (`disabled` becomes `suspended`). Suspending ends the sessions at once and keeps roles,
  prompts and history; only an `invited` person can be removed.
- **Groups follow the home** (UM-D10): a mapping into another organization is not applied; the sign-in goes on and the audit records
  `other_org`. A new person's home comes from their groups when nobody added them.
- **Default superadmin at installation** (UM-D8): `lighthouse access bootstrap` (notebook 00 step 1) installs the `email:` entries of
  `access.bootstrap_superadmins` as invited superadmins of Platform Team; idempotent; prints no address.

**Consequences.**
- *Access & roles → People* replaces *Members*; `POST /api/access/orgs/{org_id}/members` is gone (the people route does it).
- A group setup that put a new person in two organizations now gives them one; the second shows as `other_org` in the audit.
- The unsigned oauth2-proxy headers (`trust_unsigned_headers`) never count as verified: invited people behind such a proxy are
  linked only after the proxy passes a verified claim.
- Not run on Databricks.

## ADR-045: The superadmin may do everything (2026-12-19)

**Context.** AC-D3 let superadmins manage organizations, people and settings but not build, run, approve or publish, and they managed an
organization's people only where it had no active org admin. On a client workspace the one superadmin who set it up could not show the
platform's capabilities without first creating extra people and switching between them. The Lead decided after the client demo of
2026-12-19 that the superadmin is a full administrator.

**Decision.**
- **Every permission.** `superadmin` holds `["*"]` in `config/access/roles.yaml`: every permission of the catalogue, new ones included.
- **`access.override`** (part of `*`): the policy engine grants a platform role that holds it every permission on every resource, past
  separation of duties (an organization's `self_approval: blocked`), prompt sharing and a suspended organization. Decisions carry the
  rule `override`, so the audit shows that the superadmin's override, not an org role, allowed them. An approval of one's own work is
  still recorded as self-approved.
- **People everywhere.** The superadmin manages the people of every organization, also one with an active org admin.
- **Own org roles.** The superadmin may give themselves developer, reviewer or org admin in any organization (*Add person* with their own
  address, then the pencil) and take them back later (*Edit* → *Viewer*). For everybody else a person still belongs to one organization
  (UM-D1).
- **Still fixed:** nobody changes their own platform role; the platform keeps one superadmin and every organization an org admin; nobody
  suspends themselves; a suspended superadmin can do nothing. The auditor stays read-only; a platform role other than one with
  `access.override` still cannot approve or publish (the catalogue refuses it at start-up).

**Consequences.** AC-D3 is replaced. Organizations that need separation of duties against the platform team keep few superadmins; every
superadmin action is in the audit with rule `override`.


## ADR-046: One access context per request, read at once and kept for that request only (2026-12-21)

**Status:** accepted (PF1, `docs/spec-performance.md`). Builds on ADR-028 (access control); decision PD-2 fixes the
limit: access stays exactly as strict.

**Context.** The PF0 baseline showed that every API call began with four to five statements for who is asking (the
session, the person, their bindings, each organization) and a second read of the bindings for the route's permission
check, and a prompt list read the same people and resources up to seventeen times. On the client's workspace each statement is a warehouse round
trip, so an idle evaluation poll cost at least seven.

**Decision.**
- **One statement for the session** (`AccessStore.resolve_session`, the named query `session_context`): the session, its
  person, their unrevoked bindings and the organizations those bindings name, joined. Validity, expiry, idle limit,
  suspension, revocation and a binding's expiry are decided exactly as before, in `SignInService.resolve`. A person
  with a platform role needs one more read, the list of every organization, now without counting them.
- **Reuse inside one request, never longer** (`access/request_scope.py`): the store keeps what it read about the person,
  bindings, organizations, the resource map and shares until the request's handler has returned. The access middleware
  opens the scope around one request and closes it; a streaming response, which goes on after the handler, reads the
  store again. Any write that can change what was read (the store's `_execute`: grants, revokes, suspensions, status and
  organization changes, resource and share changes) empties it, before and after the write. A session's last-seen time,
  a new session and audit rows do not (nothing read depends on them). There is **no time to live and no sharing between
  requests**: a revoked session, a suspended person, a changed role or a suspended organization is seen by the very next request.
- **The built UI's own files** (`/assets/`, GET and HEAD) skip session resolution; the list is anchored to that prefix
  and data routes are never on it.

**Not done, on purpose.** No cache of permissions between requests, no token-based or signed session that skips the
store (both would delay revocation), and the touch of a session's last-seen time is PF3's.

**Consequences.** An idle `/api/evals/jobs` poll asks the store once instead of five times locally (seven or more on
the client's workspace); the Progress log of PF1 has the before and after for every PD-4 route. A new store write must
go through `_execute` (the default) unless it provably changes nothing a request reads. Code that reads access state
outside a request (the CLI, the worker) is unchanged: no scope, every read goes to the store.

## ADR-047: The access store on the operational Postgres (Lakebase), in the operational chain (PF8, 2026-12-25)

> **Status:** built locally (PF8, #281); not run on a workspace. Starts from the gate of PD-5 (`docs/spec-performance.md`):
> the Lead's measurements of 2026-12-23 on a client workspace showed the pages still slow with little data, the time being
> round trips to the SQL warehouse (log entry *X-107 to X-113 planned*).

**Context.** Every request asks who the person is and what they may do: the session, the person, their bindings and
organizations (ADR-046 reads them once per request). They sit in tables of the platform store, which on Databricks is a SQL
warehouse: each read is a round trip of hundreds of milliseconds to seconds, and a session's last-seen time and the audit
are writes to the warehouse. Postgres is the platform's relational database (decided 2026-12-20): Lakebase now, Amazon RDS for
PostgreSQL later, and the operational store of ADR-048 already runs there with its own connection, grants and migrations.

**Decision.**
1. Seven tables move: `organization`, `principal`, `principal_identity`, `role_binding`, `idp_group_mapping`, `auth_session`,
   `access_audit`. They are read and written together by `AccessStore`, and the queries join only among them.
   `org_resource` and `resource_share` **stay in the platform store**: prompts, datasets and use cases read and write
   them (SCD2, ADR-037), and no query joins them to the seven. `AccessStore` takes a second target for them
   (`ResourceTarget`), so one store object serves both.
2. **The operational chain makes them** (revision `ops_0004`), in the schema `lighthouse_ops`, with the shape the platform
   chain gave them at revision 0035. This **amends the spec's wording** "the same revision chain, revision 0036": that chain
   is written for one warehouse schema and has no way to create a subset of its tables in another store, while the
   operational chain is Postgres-only already (ADR-048) and brings its own connection (Lakebase token, direct host), grants
   (`lighthouse platform ops grant`) and the `setup_local` and readiness steps. No platform revision is added; the platform
   tables stay as they are, so switching back is a setting.
3. **The profile chooses:** `access.store: platform | ops` (`LIGHTHOUSE_ACCESS_STORE`), default `platform`. `ops` needs
   `ops_store.kind` other than `none`; without one the app refuses to start with a message naming the setting.
4. **A copy before the switch, never after.** `lighthouse access store move [--dry-run] [--refresh]` copies the seven tables to
   the operational store and compares every row by key. A row that is missing, differing (a person suspended or a role
   revoked in the platform store since an earlier copy) or extra (a mapping removed since) fails the command (exit 1,
   no "switch" message); `--refresh` brings the operational store up to date (writes, overwrites, removes). Nothing is
   deleted from the platform store. Once the operational store is in use, copying again would bring back what people
   suspended, revoked or removed there, so the command refuses when `access.store` is `ops` and when the target holds a
   session or audit line the source does not. The app, worker and jobs are stopped for the copy; the runbook says so.
5. **Access stays exactly as strict (PD-2).** Nothing is cached across requests: a suspended person's next request is
   refused (tested on the running app: 401), and sessions, bindings and the audit are read and written in Postgres.
6. The seed pack follows the people: `organization` and `idp_group_mapping` are read and written where `access.store` says.
   The sessions, people and bindings were never seeded.

**Consequences.** The access part of a request costs one round trip to Postgres (milliseconds on Lakebase; the engine uses
autocommit, so a read is not wrapped in BEGIN and ROLLBACK) and not a round trip to the warehouse; the numbers come from PF9
on the client's workspace. A person or an organization written in the operational store is not in the platform tables any
more. **The way back is not free:** `access.store: platform` shows the old rows as the copy left them, so it also undoes every
suspension, revocation and removed mapping made since the copy, and sessions that ended there but not in the platform store
work again; nothing is copied back. A deployment switches by the **profile's default** (`config/profiles/databricks.yaml`),
because the app, the worker and every job read that one file; `LIGHTHOUSE_ACCESS_STORE` on one process would leave the others
checking people against the old tables. A new workspace needs the copy too: ops revision `ops_0004` makes empty tables and the
default organization comes with the copy. Reports and notebooks that read `organization` or `principal` from the platform schema see the rows
of the day of the copy. `org_resource` and the shares keep the platform store's speed until a later item moves them.

**When the store is not there.** A connection that is gone is replaced and a read repeated once (writes use an engine that tests the connection first, and are never repeated blindly); an unreachable database raises `AccessStoreUnavailable`, which the catalogue answers with a 503 notice that says sign-in is down (not the conversation-storage notice, which also names psycopg); the session is never ended because of it. An app identity that was never granted raises `AccessStoreNotGranted` and the notice *Sign-in and access checks are not set up yet*, which names `lighthouse platform ops grant` (tested on local Postgres with a role that stands in for the service principal: refused before the grant, read and write on all seven tables after it, no structure changes, tables the owner makes again stay usable). A missing table stays the *setup behind* notice; `access.store: ops` without an operational store stops the app at start.

**Not done / open.** Nothing ran on Lakebase: the role, the grants (`ops_grant_statements` cover every table of the
schema) and the token path are the same as for jobs and need the Lead's OK to try. The Doctor has no check of the
access store yet; `setup_local` has one. Amazon RDS for PostgreSQL needs no change of code, only the connection of the
operational store.

## ADR-048: Background jobs on PgQueuer in an operational Postgres store (2026-12-21)

> **Status:** accepted (Q0, #171). Measured locally and on the Free Edition workspace (Lakebase, with the Lead's OK,
> 2026-12-21). The worker's hosting on **enterprise** Databricks stays open: Free Edition refused to create a second app, so it is
> tested on the enterprise workspace before Q3 chooses the mode there. Q3b (2026-12-21) built the continuous serverless job and
> measured our worker on Lakebase from a laptop; the in-region run of that job was refused by the daily compute allowance.

**Context.** Long actions block the person who starts them and are lost on a restart (`docs/spec-async-jobs.md`). The
plan puts them on a queue in Postgres (QD-1 to QD-11) with PgQueuer as the engine. Before Q1 builds the store, the
spike (`scripts/spike_pgqueuer.py`) checked the library on our own database. The POC runs today on Databricks **Free
Edition** but goes to an **enterprise Databricks** workspace, and from the dev environment to **AWS** (Amazon RDS for
PostgreSQL); every answer is recorded per environment so that a Free Edition limit is never taken for the design.

**Measured** (PgQueuer 2.3.1, Postgres 16, local `demo-pg`, 2026-12-21; `python scripts/spike_pgqueuer.py all`):

| Question | Answer | Measurement |
|---|---|---|
| Install and upgrade in our schema | `pgq upgrade` creates everything in schema and prefix of our choice (`--schema`, `--prefix` or `PGQUEUER_SCHEMA`/`PGQUEUER_PREFIX`); a second `pgq upgrade --plan` says *already up to date*; `pgq verify --expect present` passes | upgrade 0.3 s; idempotent |
| Enqueue together with our own row | Yes, on an autocommit psycopg connection inside `conn.transaction()`: a rollback leaves neither row, a commit both | 0 rows after rollback, 1 after commit |
| Dedupe | Native `dedupe_key`: a second enqueue raises `DuplicateJobError`, or returns `None` with `on_conflict="skip"`; it holds only while the job is queued or picked (partial unique index) | 1 queue row for 3 enqueues |
| Wake-up with NOTIFY | A worker LISTENs; an idle worker starts a new job at once | p50 59 ms, p95 93 ms |
| Wake-up without NOTIFY | There is **no listener switch** in 2.3.1 (the spec's `--listener-mode disabled` does not exist): the worker also polls every `dequeue_timeout`, so a lost NOTIFY (a transaction pooler) costs up to that interval, never the job | p50 9.0 s, p95 9.6 s at `dequeue_timeout` 10 s; the spike enqueued each job 0.7-1.9 s after the worker's last poll, so this is close to the worst case: random arrivals wait about half the interval on average |
| Throughput, 1 and 3 workers | Scales with workers; no job ran twice; work spread evenly (102/104/94) | 300 jobs of 50 ms, 4 at a time per worker: 24.7 jobs/s on 1, 76.5 on 3 (3.1 times) |
| A worker killed during a job | Another worker runs the job again once the heartbeat is older than `heartbeat_timeout`; the first run never finished, so **handlers must be idempotent** | re-run 6.0 s after SIGKILL at a 6 s timeout; the job ran twice |

**Measured on Lakebase, Free Edition** (autoscaling project, 1 CU, Postgres 16.16; spike run from a laptop about 270 ms away,
so the timings carry that distance; the endpoint was switched on for the run and off afterwards):

| Question | Answer | Measurement |
|---|---|---|
| Install and upgrade | Same as locally: `pgq upgrade` in our schema, a second plan is empty, `verify` passes; the signed-in identity created the schema | upgrade 8.7 s (many round trips at 270 ms) |
| Enqueue with our row, dedupe | Same as locally | atomic; `DuplicateJobError` / `None` |
| NOTIFY, direct host | Delivered | 266 ms (about one round trip); spike wake-up p50 0.8 s |
| NOTIFY, pooled host | **Not delivered** (transaction pooler); the worker must use the direct host, or rely on polling | nothing within 8 s |
| Throughput from a laptop | Bound by the round trip, not by Lakebase: every job costs a few round trips. A worker in the same region as Lakebase is expected to come close to the local numbers; Q3 measures it there | 1.7 jobs/s on 1 worker, 4.9 on 3; no job ran twice |
| Heartbeat re-run | Same as locally | re-run 8.3 s after SIGKILL at a 6 s timeout |
| Token and open connections | The OAuth credential is checked **only when connecting**: an open connection kept working past its token's expiry; a new connection with an expired token is refused | open connection fine at 455 s with a 330 s token |
| Idle compute | A connection that only LISTENs does not keep the endpoint active: it went IDLE about 3-4 min after the last query. A query every 20 s kept it ACTIVE for the whole test. A polling worker therefore keeps Lakebase compute running | states logged every 20-75 s |
| Endpoint switched off | Twice the endpoint was found **disabled** a few minutes after the last activity, without anyone in the session stopping it; an open connection then ends (`AdminShutdown`). Most likely Free Edition's own idle stop; not seen on enterprise | 2 of 2 idle periods |
| A second app | **Refused** twice ("Cannot create Databricks App, please try again later") with 1 app in the workspace; Free Edition documents up to 3 apps per account and stops apps 24 h after a start | worker-app test not possible |
| Our worker, direct host (Q3b) | The worker (`python -m lighthouse_worker.probe`) on the store at `ops_0001`, migrated and granted by `lighthouse platform ops upgrade` / `grant`: every job succeeded; jobs cut off by the endpoint stop below ran again after the heartbeat timeout | 44 of 44 jobs; from the laptop about 4.4 s a job: 8 short connections a job, each several round trips at 270 ms (locally 11 ms each); credential reuse (40 min) removed the credential call per connection. In region this cost is expected to vanish, not measured |
| Our worker, pooled host (Q3b) | PgQueuer's listener health check fails (`FailingListenerError`): NOTIFY does not pass the transaction pooler; jobs still ran by polling. The ops store now **refuses** a `-pooler` host | 21 of 23 jobs within the test's 300 s |
| Endpoint stopped under a connected worker (Q3b) | Free Edition disabled the endpoint about 20 min after it was switched on, **while the worker was connected and working** (`AdminShutdown`); not only after idle periods | 1 of 1 long run |
| Worker as a serverless job (Q3b) | **Refused**: "Triggering new runs … is currently disabled temporarily" (the workspace's daily compute allowance, 2026-12-21); the in-region measurement waits for the allowance | hosting test not run |

**Per environment:**

| Point | Local | Free Edition (POC today) | Enterprise Databricks (POC target) | AWS (dev environment) |
|---|---|---|---|---|
| Operational store | Postgres in the developer stack | Lakebase autoscaling project, 1 CU, scale to zero | Lakebase sized for the workspace (more CU; no automatic disable expected, not measured) | Amazon RDS for PostgreSQL |
| `pgq upgrade` in `lighthouse_ops` | measured | measured; run by the identity that runs migrations and owns the schema | same; the app's service principal needs a role and grants on the schema (PF7) | same as local |
| Worker connection | direct | **direct host** (the pooled host drops NOTIFY); reconnect with a fresh token, since a suspend or disable ends the connection | direct host; reconnect with a fresh token | direct, not through RDS Proxy (expected to pin LISTEN sessions; not measured); Secrets Manager or IAM authentication |
| Idle cost | n/a | a polling worker keeps the 1 CU running and uses the daily allowance: on Free Edition the worker runs embedded; **Q3 builds** an idle stop (the run loop ends after a quiet period and restarts on the next enqueue) so Lakebase can scale to zero | a running worker keeps Lakebase active: sized and paid as an always-on service | always on |
| Where the worker runs | its own process or compose service | **embedded** in the app (QD-8; profile default `worker.mode: embedded`); a second app was refused, apps stop after 24 h | built (Q3b): a continuous serverless job (`resources/optional/worker.yml`, `scripts/worker.py run`) with the app on `LIGHTHOUSE_WORKER_MODE=service`; *its in-region measurement is still open* (`scripts/worker.py probe` in the same task) | its own ECS service, scaled on queue depth |

**Decision.**
- **PgQueuer `>=2.3,<3`** (optional extra `jobs`), always behind the `JobQueue` port (QD-3); the in-memory adapter serves tests.
- **Store:** schema `lighthouse_ops`, prefix `lh_`, PgQueuer's objects applied only by `pgq upgrade` from our migration step after
  our `alembic_ops` revisions (Q1); it is idempotent, so every deploy runs it.
- **Enqueue** writes our `job` row and PgQueuer's queue row in one transaction on one autocommit connection (`conn.transaction()`).
- **Dedupe:** our unique index on `job` stays the rule (it also covers finished jobs); the same key may also go to PgQueuer.
- **Settings:** `dequeue_timeout` 5 s (a lost NOTIFY costs at most 5 s; an idle worker polls a few cheap queries every 5 s);
  `heartbeat_timeout` 30 s (heartbeats go out at half of it whatever the job's length, as PgQueuer's `QueueManager.run` documents, not measured; a lost worker's job
  restarts after about 30 s, as measured at 6 s).
- **Handlers are idempotent** and declare it in the registry (QD-4); a re-run must give the same result and the same records.
- **Live updates (Q4):** each API process holds one `LISTEN` connection on the store while any job stream is open
  (`jobs/feed.py`, `JobWakeups`); streams close after 5 minutes and the browser reopens them, so on Lakebase an open
  Activity tab, like a polling worker, keeps the compute from scaling to zero.
  NOTIFY is trusted only after one has arrived on the current listening connection: a pooler can accept `LISTEN`
  and drop every notification, so until then streams poll with backoff (2 s, growing to 15 s) instead of waiting for
  a wake-up; nothing is lost either way, since every cycle re-reads the person's changed jobs.
  **X-110:** the listener sends one notification itself, so the path is trusted without waiting for a job; while it
  is trusted an idle stream reads nothing until woken, and looks up access before sending a job and every 60 s
  (a lost notification is read then). Streams end after 270 s.
- **Worker hosting** follows QD-8: embedded where only one app runs (Free Edition today), its own service where the platform allows;
  the enterprise choice is made by the open hosting test, not by Free Edition's limits.
- **Connections:** the worker uses the direct host, reconnects with a fresh credential whenever a connection ends (token, suspend,
  disable). 2.3.1 polls every `dequeue_timeout` as long as its run loop runs, so letting Lakebase scale to zero on Free Edition
  needs an idle stop in the embedded worker: **Q3 builds it** (see the Q3 spec); it is not available yet.

**Consequences.** Q1 builds the store and the upgrade step with these settings; Q2 the port and the transaction; Q3 the worker, its
reconnect with fresh credentials and its modes. The hosting row for enterprise Databricks is filled in by Q3's test on that workspace.
Nothing in the design depends on a Free Edition limit: an endpoint that switches off or a refused app costs wake-up time or forces the
embedded mode, never a job.

## ADR-049: Three modules with enforced boundaries, and the path to separate repositories (2026-12-21)

**Status:** accepted (Lead, item Q12; spec `docs/spec-async-jobs.md` QD-10, QD-11).

**Context.** Background jobs add a worker beside the API (ADR-048), and the target is separate repositories for core,
API with web, and worker. Code that has grown together cannot be split by moving folders; the boundaries have to hold
before anything moves, and every assistant (Claude Code, Copilot) has to see the rules of the module it works in.

**Decision.**
- **Modules:** core (`src/lighthouse_poc` except `api/`), api (`src/lighthouse_poc/api`), web
  (`apps/lighthouse_demo/web`), and the worker when Q3 adds it. Q13 moves them into `packages/core`, `services/api`,
  `services/worker`, `services/web`.
- **Imports are contracts** (`import-linter`, `[tool.importlinter]` in `pyproject.toml`, run by `pytest` through
  `tests/test_module_boundaries.py`, so by `check_before_pr.py` and CI): core never imports the API. The jobs
  package (Q2) and the worker (Q3) bring their contracts in the same pull request (worker never imports the API; API
  and worker meet only through the jobs contracts); the test fails when the package exists without them, and when a
  new core package is missing from the contract. What core needed from the API moved to core
  (`prompt_service`, `dataset_records`, `prompts.resolve_prompt`); the API re-exports the old names.
- **Web and API meet only over HTTP.** The OpenAPI schema is committed (`apps/lighthouse_demo/web/openapi.json`,
  `scripts/export_openapi.py`); the build generates TypeScript types from it (`openapi-typescript`,
  `src/generated/openapi.ts`). A stale schema, a stale generated file or a path the client calls that the API does not
  define fails the checks; request bodies in `src/api.ts` are typed from it (`send<"Model">`), so a changed request
  model fails `tsc`. Responses are untyped in the schema today (no `response_model`); typing them is follow-up work per
  route, not a precondition.
- **Context travels with each module:** `AGENTS.md` per module folder (written so it ships to the client), a
  `CLAUDE.md` beside it that imports it, and `.github/instructions/<module>.instructions.md` (`applyTo` the module's
  paths), the same in the client's Copilot kit. The shared rules moved from `CLAUDE.md` to `docs/rules/`
  (`engineering.md`, `team-workflow.md`) unchanged; `CLAUDE.md` imports them, so nothing an assistant reads was lost.
- **The board has an *Area* column** (`core`, `api`, `worker`, `web`, `docs`); `ledger.py status --area` filters by it.
  At the split each repository takes its module's rows.

**Consequences.** A pull request that crosses a boundary fails before review. Changing a route means committing the
new schema and types with it. The worker module adds its context files and contracts when it is created (Q3).

## ADR-050: Evaluations as background jobs; a run's traces kept in the job store for 30 days (2026-12-22)

**Status:** accepted (Lead, item Q6; spec `docs/spec-async-jobs.md` Q6, QD-1, QD-5, QD-6).

**Context.** Evaluations ran in the API process (`api/jobs.py`, ADR-008's path from the app): one at a time, kept in
memory, lost on a restart. Reading a run's traces for the results page was a trace search inside the request (up to
120 s on Unity Catalog trace storage), cached in the API's memory and warmed by daemon threads. The job store
(ADR-048) so far held no prompt or response text.

**Decision.**
- **`eval.run`** (`eval_jobs.py`, core) runs `lighthouse eval --json` in a child process in the worker: the CLI's path
  unchanged, its own usage tracker, a crash never takes the worker down. Cancel and the kind's timeout stop the child.
  Progress is the CLI's stage and case count. A BLOCKED verdict is a succeeded job (the verdict is evidence for a
  reviewer, never an approval); no verdict fails with the catalogued `eval_no_verdict`, its CLI error in the log only.
  Fair use: one running per person, two per organization, two at once in all (child processes; the in-memory
  engine keeps a kind's `concurrency_limit` as PgQueuer does). The dedupe key is per person, so a colleague's identical
  request is their own job, which they can follow. The child never outlives its job: it is stopped when the handler
  leaves for any reason, when the worker shuts down (the job is handed to the next worker, `WorkerStopping`), and it
  ends by itself when its worker is killed (`exit_with_parent`).
- **`eval.traces`** follows a run, as the person who started it (or started by the results page for runs from before
  Q6 or from the CLI). It searches the run's traces once and keeps them as its result: each case's request, response
  and assessments. This is the first text in the job store, so: the result is read only through the prompt's scope
  (the route checks the run's organization and prompt share, ADR-043); the job list, detail and live feed show counts
  only (`JobKind.result_view`), also to the person who started it, and `result_permission` is `eval.view`; it is
  cleared after 30 days (`JobKind.keep_result_days`, the worker's hourly `jobs.clear_results` schedule); it is never
  logged and never in observability tables. The text is synthetic case data and model output, the same the MLflow run
  already holds. Only a complete load (a trace for every case) is kept 30 days; a partial or empty one is read again
  after ten minutes (traces arrive late); a failed search fails the job (retried once) and the page shows its notice
  with *Load again*, never starting loads on its own; a review decision loads the copy again, so the reviewer's
  assessment shows (with the run's case count, so a half-loaded copy is not kept 30 days).
- The first open starts the load from `GET /api/evals/runs/{id}/traces`: a read with a side effect, accepted
  because it starts at most one load per run at a time (`dedupe_while_open`), reads only what the run already holds
  and needs `eval.view`. *Load again* is a person's deliberate state change, so it is
  `POST /api/evals/runs/{id}/traces/reload` and carries the CSRF header like every other.
- `POST /api/evals/jobs` and configuration runs answer `202`; the old list, detail and cancel routes went (Activity
  reads `/api/jobs`). The registry refuses to retire a version while an `eval.run` job for it waits or runs.

**Consequences.** Evaluations survive an API restart with a worker service, wait their turn fairly, and show in
Activity like every job; the results page never waits on a trace search. The job store now needs the same care as
the MLflow run for the 30 days (the operational database's access and backups, ADR-048). A run's traces are a copy:
MLflow stays the record, and a cleared result is loaded again on the next open.

## ADR-051: Background-job limits set by superadmins in the app (2026-12-22)

**Status:** accepted (item X-68).

**Context.** Since Q7 every job kind's fair use (running at once per person and per organization, waiting per person)
and a worker's size (`worker.max_concurrent`) are profile settings: changing one needs a deployment and a restart. The
Lead asked that superadmins change them in the app, for every kind, not only the Playground.

**Decision.**
- **Table `job_limit`** (Alembic 0037, `ai_marketplace`): one row per kind and the row `*` for every kind; an empty
  value or no row is the deployment's (profile `jobs`, `jobs.kinds`, `worker.max_concurrent`). Nothing is copied at
  upgrade, so an environment behaves as before until someone saves a limit.
- **One place reads it:** `FairUse` (the job service) asks `LiveJobLimits` (`platform/job_limits.py`, 15 s time to live
  on Postgres, 10 min on a SQL warehouse). **Readers never wait** for the table: the job service reads the limits
  while it holds a job's lock, so the table is read again in the background and readers get the last value; a save
  reads it at once, and a worker reads it once when it starts. For one value of one kind the first that is set counts:
  saved for the kind, the profile's for the kind, the kind's own default in code, saved for every kind, the profile's
  for every kind. Tables that do not answer leave the deployment's values: a limit never stops the platform.
- **Applies without a restart:** in the API at once (it reads again after a save), in every worker within the time to
  live. A worker's size applies when it next starts: a running worker cannot resize its pool, and the page says so.
- **Who:** the new permission `jobs.limits.manage`, held by superadmins only (`["*"]`), checked in Platform Team like
  the gateway's connection, because the limits hold for every organization; organization admins do not hold it. Every
  save is in the access audit (`job_limit`, saved or reset).
- **Bounds:** 1 to 100 per person, 1 to 1000 per organization and waiting, 1 to 256 per worker: a typo can neither stop
  a kind for everybody (0) nor open it to thousands of runs at once.
- **Page:** *Admin → Job limits* (feature `activity`): the value in force for each kind, marked *set here* when it was
  saved in the app, and an edit dialog with the deployment's value as the hint.

**Consequences.** Superadmins tune throughput and fairness while the platform runs; the profile stays the baseline and
the fallback. A worker service on another host follows the table within the time to live. Not tested on a workspace
(SQL warehouse) yet.

## ADR-052: Datasets and imports as background jobs; no personal data in the job store (2026-12-22)

**Context.** Q9 moves the slow dataset and import work out of the request: large uploads and their checks, adopting a
golden set, large people files and seed packs. A job's result is kept in the job store (ADR-050) and shown in
Activity. A people import's answer holds every row's e-mail address and outcome; an upload check holds record text.

**Decision.**
- Small requests answer inside them as before; above `jobs.inline` (200 records or rows, 256 KB, profile settings) an
  upload, its check and a people file become a job (`202`). Adopting a golden set is always a job. A job runs only
  where the worker reaches the API's platform tables; on a profile without them everything stays inline.
- The API checks everything it can at once (the use case, the dataset, the name, who may manage people) and puts what
  the job needs in its payload. A payload travels only in the queue entry (ops_0001), never in the job table.
- **No e-mail address in the job store.** A people-import job keeps counts only. Each row's outcome goes to the access
  audit (`person.import.row`) under the job's ID as `request_id`: the person by principal ID, a refused row by its
  number and reason, never an address. The administrator who imported reads the rows and the result CSV from the
  audit (`GET /api/access/orgs/{org}/people/import/{job}`), with the e-mails read from the platform's principals.
- An upload check's reviewed records (synthetic case data) are kept one day for the person who asked; lists and the
  live feed show counts. Dataset writes keep their summary (name, version, counts) 30 days.
- Writes are never retried; the same upload, adoption or file clicked twice returns the open job, per person (QD-4).
- `lighthouse platform seed import` runs in place by default (notebook 00 unchanged); `--background` queues a
  `seed.import` job, refused where jobs are kept in memory.

**Consequences.** Large uploads and files no longer hold a request open, and people's addresses stay where they
already were (principals, audit). The people import's result is as complete as the audit; a row the audit failed to
record (logged as `access_audit_write_failed`) is missing from the result, never invented.

## ADR-053: Chat turns as background jobs; a turn's progress kept with its conversation (2026-12-22)

**Context.** Q11: a chat turn ran inside the request that streamed it, under one process-wide lock, and was lost when
the person left. As a job it must be streamed while the page is open and shown again when the person comes back, so
its progress has to live somewhere both the worker and the API read.

**Decision.**
- Every turn is a `chat.turn` job (`lighthouse_poc/chat_jobs.py`). The API checks the agent and the conversation,
  stores the question and queues the turn; the worker runs the agent and the API streams the turn's events.
- **A turn's progress lives in the conversation store**, with the conversation (tables `chat_turn`, `chat_turn_event`;
  deleted with it), never in the job store: the job keeps counts (answered, tool calls). The final answer is the
  assistant's message, as before.
- Usage is tracked per thread (Q7), so turns run side by side without the process-wide lock. Fair use as the
  Playground's: 3 replies running at once per person, 50 per organization (profile `jobs.kinds.chat.turn`, which also
  covers a process's own kind).
- **Stop** cancels the job: the call already sent is waited for, nothing more runs, no answer is saved and the turn
  ends `stopped`. Turns are never retried; a worker that stops hands the turn on and it starts again.
- **Where a turn runs follows where its conversation is.** With the conversation store in Postgres or Lakebase (shared)
  a turn is `chat.turn` and any worker on the queue may take it (a separate worker service reads
  `LIGHTHOUSE_SESSION_STORE`). With SQLite (a file of one process) the app registers its own kind
  `chat.turn.local.p<id>` before its worker starts: a worker takes only kinds it registered, so no other process on the
  same queue takes a turn it cannot see (the live run found the running local app taking another process's turns).
  Such turns cannot outlive their process: at its next start the app ends the ones it left (`failed`,
  `job_interrupted`).
- The agent is built inside the turn, so an agent that cannot run here ends the turn with its own notice.
- A reply raises no finish notice: the conversation shows it; Activity lists it.
- An error raised in the worker reaches the page as its catalogued notice: the worker stores the error's class names,
  never its text.

**Consequences.** A reply survives the person leaving and shows when they return; several people's turns run at once.
The conversation store holds a turn's events (tool summaries, the answer) next to its messages. A separate worker
service needs the conversation store in Postgres or Lakebase (PF7).

## ADR-054: The model register: which models may be used (2026-12-23)

**Context.** The catalog (ADR-041) says which models the platform can call, not which ones the company has approved.
Approvers (an AI council, enterprise architecture) need one place for what is allowed, with history, that the platform
itself obeys, and that cannot be bypassed by an API, the CLI, a job or an agent (`docs/spec-model-management.md`, Part A).

**Decision.**
- **The register is data**, edited in the app (CSV import follows in MM9), kept like the catalog as slowly changing rows
  (`model_register`, revision 0039; decisions in `model_decision`, written once). An environment's real list never goes into
  the repository, the seed pack or the hand-over zip (a test pins it).
- **Three modes** in the profile, `model_register.mode`: `off` (default; nothing is checked, the register is not read),
  `warn` (what would be refused is shown and logged) and `enforce`. Like the access mode, it is deployment configuration.
- **One rule in core** (`platform/model_register/policy.py`, `ModelPolicy`): *allowed*, *not allowed* or *cannot tell*, with the
  reason. It is asked where a model is offered (`OfferedModels`) and where it is called (`build_chat_model`,
  `build_embedding_model`, `build_judge_binding`, and the catalog verification clients), so nothing goes round it; a test
  finds every place that builds a model client. In `enforce`, a register that cannot be read keeps its last known state;
  without one, calls are refused. The built-in test model that makes no call is always allowed.
- **What cannot be matched is not allowed:** a catalog model without a register entry, a version inside the entry's rule, or
  a platform the entry lists. Version rules are an empty text, an exact version, a range or `6.x`, compared number by number.
- **The role `model_council`** is an organization role that counts only in Platform Team (like `model.catalog.edit`) and is
  granted by superadmins only: it carries `model.register.decide`, which an organization admin does not hold, and an admin
  cannot grant what they do not hold. It reads like a viewer, so it opens no other organization's prompts.
- **Administrators propose, the council decides.** In this item people only propose and edit. **An edit of what the council
  agreed to sends an *allowed* entry back to *proposed*:** what is enforced (provider, model, versions, platforms, type,
  uses) and also the conditions and the review date, which are not enforced when a model is called but belong to the
  approval (otherwise an administrator could drop the conditions or keep postponing the review). An edit of a rejected or
  withdrawn entry proposes it again. The note, the approval reference and the release and retirement dates stay freely
  editable and keep the status. (Decided by the Lead on #232.) A catalog model may name any register entry, so the form
  warns when the providers differ but does not refuse.
- **A register that cannot be read is a state, not an answer.** In `enforce` the first question waits for the catalog and the
  register (on a SQL warehouse they are read in the background); one that cannot be read gives the retryable notice
  `model_register_unreadable`, never "not allowed", so nobody is told to propose a model that is already allowed.
- **An approval made before the model was added comes in by file and waits as `to_confirm`** (MM9, MG-D7; decided by the
  Lead on #268): a fifth status, kept in the same text column (no revision). A row marked `allowed` needs the approval's
  reference and counts as an earlier approval only for an entry the council has not decided on (new, proposed, to
  confirm). Imported by a council member (`model.register.decide`, checked in `audit` as in `enforce`) the entry is
  allowed at once and the approval is written to `model_decision` with source `csv`; imported by anyone else, or on an
  entry the council member saved since the last decision (their own proposal, MG-D6; decided by the Lead on #268), it
  waits as `to_confirm`, which counts as not allowed until the council confirms it (MM11). For an allowed entry a file
  follows MG-D14 like the form; a row for a rejected or withdrawn entry is refused in words. An edit of what an approval
  to confirm covers proposes it again, like an allowed entry. A file never rejects, withdraws or deletes.

**Consequences.** Until the council page exists (MM11) an entry becomes *allowed* in the app only through a council member's
file (MM9), so `enforce` is for later;
`warn` already shows what would be refused. A client that calls a provider directly, past Nebula and its gateway, is outside
what the register can enforce. Rollback is the profile: `warn` or `off`; no data changes.

## ADR-057: Logging and timing follow OpenTelemetry (X-113)

**Context.** The old formatter printed a fixed list of fields and dropped the rest without a sign: 141 of 298 log
calls lost at least one, the error reference among them. Only the `request_timing` line had a request ID, and outside
SQL nothing was timed. The client's monitoring tool is not named yet and the platform is to move to AWS.

**Decision.**
- One JSON line per record in the OpenTelemetry log data model (`timestamp`, `severity_text`, `severity_number`,
  `body`, `scope`, `trace_id`, `span_id`, `resource`, `attributes`), with OpenTelemetry's semantic names where one
  exists and `lighthouse.*` otherwise. `logging_config.py` holds the mapping and the list of fields.
- One trace per request, taken from the `traceparent` header or started afresh, carried into the jobs the request
  starts (in the queue entry). It replaces our own request ID; the error reference stays.
- A span per outside call (`sql` by operation and table, `db_connect`, `lakebase`, `mlflow`, `gateway`); they feed
  `Server-Timing` and `request_timing`, and one slower than `LIGHTHOUSE_SLOW_CALL_MS` is written as `slow_call`.
- Only `telemetry.py` imports OpenTelemetry. It has its own tracer provider and **never attaches our spans to
  OpenTelemetry's global context**, so MLflow's traces (prompt and answer text) neither hang under ours nor leave with
  them; MLflow's OTLP exporter is switched off in every process that imports the platform. No automatic
  instrumentation packages.
- The API and the worker write through a bounded queue, so a slow output holds no request up; dropped lines are
  counted. Command line and tests write at once.
- A field not on the list is left out and named in `lighthouse.dropped_fields`, and fails the test run.

**Not in this decision.** Sending logs or spans to a tool (exporter, address, token); `add_span_processor` is where it
goes. Lakebase spans cover connecting and a transaction, not each statement.

**Consequences.** Anything that read the old keys (`timestamp_utc`, `message`, `level`, `request_id`, flat fields)
must read the new ones. MLflow's HTTP calls are timed by wrapping one function of the installed MLflow; a version
without it logs `mlflow_calls_not_timed` and runs unchanged.

## ADR-061: Assessing a model before it is allowed: parameters as data, a grant tied to the job (2026-12-24)

**Context.** The register (ADR-054) refuses a model nobody has allowed, yet the council needs evidence about that very model.
So the model must be callable by its own assessment and by nothing else (`docs/spec-model-management.md`, MG-D7, MG-D8).

**Decision.**
- **Parameters are data** (`model_parameter`, revision 0040): a limit and a requirement (*required* or *information*) per
  parameter, versioned like the register: a change is a new version. Each result row keeps the parameter version and the limit
  in force, so a changed limit never changes an earlier assessment. The starter set is inserted by the revision. Only facts can
  be added in the app; a measure needs code (a `Measure` class in `platform/model_assessment/measures.py`, kept in a registry).
- **The assessment is a job** (`model.assess`): it runs the synthetic screening (`config/assessment/screening.yaml`, 40 cases)
  and queues one `eval.run` per golden set and chat model, then writes one result per parameter and model. Only a measured value
  on the right side of its limit is *met*; a call that failed, timed out or returned nothing counts against the model or leaves
  the value *missing*, never *met*. The judge must be of another family than both models, otherwise quality is *missing* and the
  golden sets run without judges. The scorecard states facts; it never approves a model (the council does, MM11).
- **The grant (MG-D8).** The job makes a random secret and stores only its hash on the assessment row. The secret is held in a
  context variable by the job, and handed to the evaluations it starts in their job payload and, from there, in the environment
  of their child process, where `lighthouse eval` adopts it. `ModelPolicy` accepts the grant only while the assessment row says
  *running*, the hash matches, the model is one of the two assessed, and the caller is the person who started it. When the job
  ends in any way (finished, failed, cancelled, or found ended when the page reads it), the row leaves *running* and the grant
  stops working. The API never holds a grant, so no other entry point can use it; the model is not offered anywhere (`offered`
  does not look at grants). The secret sits in the job's payload for the job's life (the payload is not shown by any route and
  the evaluation's result leaves it out); it is never logged.
- **Decides nothing** looks at the determination field *and* at the sentences of the answer, with the same wording the
  assistant's guardrail uses (`DECISIONS`), so a summary that says the benefit is payable does not pass beside a correct field.
- **A golden set that gave no result** is never left out: with one of two missing, quality and the hard gates are *missing*
  ("1 of 2 golden sets gave no result"). Golden sets are chosen through the same checks as Run evaluation (the person's
  prompt, the organization's dataset, a version that is not retired).
- **No answer text** is written to a table, a log or a job result: a result holds a number, a count of cases, an evaluation run
  ID, a reason in words and, for a fact, the value and source a person typed. Observations keep answers in memory only.
- **Cancel** stops the screening between calls and cancels the evaluations the job started; nothing is written for a half
  assessment. A job picked again after a lost worker starts over and writes the same rows once; a person's facts stay.

**Consequences.** A model can be assessed before it is allowed, in `enforce` too, without a switch in the register. The
screening and the golden sets cost model calls: the dialog says how many and the estimated cost before it starts. Embeddings
models are screened with a retrieval check; speech and other types have facts only.

## ADR-055: Replacing a model: an upgrade per organization, evaluated on both models with the same pin (2026-12-24)

**Context.** A provider ends a model; each organization has to see how its own prompts behave on the replacement before an
agent is switched (`docs/spec-model-management.md`, Part B, MM-D3 to MM-D10). The evidence must come from evaluations that
differ in the model and in nothing else.

**Decision.**
- **An upgrade belongs to one organization** (`model_upgrade`, `model_upgrade_item`, revision 0041): one model, one
  replacement, the organization's own prompts; at most one open upgrade per organization and model, kept by one statement
  (`INSERT ... WHERE NOT EXISTS`) behind a lock, so two starts at once make one upgrade. Another organization's upgrade is a
  plain 404, the same answer as for one that does not exist.
- **One open upgrade per organization and model is kept by the database where it can:** on Postgres a partial unique index
  (`model_upgrade_one_open`), on Delta by the insert and by Delta's refusal of a write that races another
  (`DELTA_CONCURRENT_APPEND`, seen on a real workspace). A start that loses either way answers as one that saw the open
  upgrade. The lock in the service covers one process only.
- **Each item is pinned when it starts** (MM-D6): the published version of the prompt, the golden set as a digest of its
  records, the scorer version of its evaluation spec and the judge. Both evaluations are the same request except `model`, so a
  difference cannot come from anything else. Evaluating an item again pins it anew (the published version and golden set as they
  are now) and replaces both runs; a decision a later item adds (MM5) is cleared with them, because the evidence it rested on is gone.
- **All or none.** The two jobs of every prompt are queued in one transaction (`enqueue_all`, X-87), after a check of how many
  fit (each prompt takes two): with too little room nothing is queued and the answer says how many prompts fit now.
- **State is derived, never stored**: `evaluating`, `failed`, `outdated`, `to_review` from the jobs, the runs and what is current
  now; the decision, switch and rollback columns exist for MM5. Run IDs are written to the item when a finished job is read, so
  they outlive the job's own result.
- **The replacement** is a chat model of the catalog, approved or candidate, with no notice of its own, offered by the register
  by the mode it is in, and of another family than the judge that scores the evaluations (MM-D9). Only app chat models are
  replaced (MM-D7).
- **Cancelling** stops the open jobs (also those of a colleague, which the job service reads and stops without a viewer check
  because the upgrade's organization was checked first) and keeps the finished runs.
- **What the person may see:** a prompt that is not shared with them (ADR-043) stays in the count of the upgrade, with its
  state and nothing that names it (`prompt_hidden`). What cannot be read (registry, golden set, notices) is never taken for a
  fact: a start stops when notices cannot be read; an item is not *outdated* because a read failed (`unread`). Runs are written
  to an item only where it still has the job they came from. The list counts prompts by state without *outdated*.
- **A replacement has no notice at all** (the Lead's decision on MM-D9): neither retiring nor deprecated, in an upgrade and
  in the Catalog's notice dialog alike.
- **No prompt or answer text** is stored: IDs, versions, digests and numbers only.

**Consequences.** MM3 has no page: the evidence view (MM4) builds on the answer of `GET /api/platform/model-upgrades/{id}`;
`cases` (better, same, worse per case) is `null` until MM4 fills it in. An upgrade is read as the person who asks, so a colleague sees the runs but opens the evaluation jobs only as
far as the job list allows.

**MM5 amendment (decision, switch, rollback; no new ADR).**
- **The decision belongs to the item, never to the prompt** (MM-D5): rejecting a replacement leaves the prompt's own decision and
  `@champion` as they were. It rests on the evidence checks of a release decision (X-91, X-80) run on the candidate run, and needs
  a reason of 5 to 1000 characters. It is refused while the item is `evaluating`, `failed` or `outdated`. The starter of the
  upgrade counts as author of the choice, so `self_approval: blocked` stops them approving it.
- **Switch = new agent versions** (MM-D8): every agent of the prompt in the organization that runs on the old model (or follows
  it as the app's default) gets one new version with the replacement; its row, the new version and the item's `switched_at`
  are written in one list of statements, so a failure changes no agent. `agent.edit` is checked on each agent before anything is
  written; one refusal stops the whole switch.
- **Rollback** gives the same agents their previous model (or "follows the default") as one more version each. It is refused,
  with the reason, once the old model is retired or an agent was changed by hand after the switch; an agent that is retired
  or gone is skipped. One decision, switch or rollback runs at a time per process; the item's conditional updates
  (`switched_at IS NULL`) keep a second one from recording twice.
- The replacement is checked again (MM-D9, notices read strictly) for an approval, the switch and its impact; a decision or switch is not made while the published version or golden set cannot be read (a rollback does not depend on it). The decision is written only where the item
  still has the candidate evaluation whose evidence was checked. One lock serves decide, evaluate again, cancel, switch and
  rollback. The upgrade is `done` when every item is switched or rejected; if closing it fails after the agents changed, the
  switch stands and the next read closes it. A decision and a switch read the published version afresh (the page's 30 s cache is only for the page that polls). A rollback gives an agent that followed the app's default the old model as its own once the default is no longer the old model. On a SQL warehouse the agents' statements run one after the other and the item's record last, so a switch that stops halfway can leave agents on the replacement while the item is still approved; the runbook says to set them back by hand before switching again (Postgres: one transaction).

## ADR-063: An index of prompts, versions and experiments in Postgres; a listing page reads Postgres only (PF12, 2026-12-26)

> **Status:** PF12 (the index and its upkeep) built locally (#285). The pages that read it are PF13; ownership and sharing are
> PF14. Nothing here ran on Databricks. Measured on the client's workspace (release v11, `docs/spec-performance.md` part B):
> the prompt list takes 0.65 s warm and 7.59 s the first time after a start.

**Context.** A listing page draws a list; MLflow answers one prompt at a time. The Prompt Registry makes one call for the
names and at least two per prompt (its versions, its aliases), kept five minutes in the process, so it is slow again after every
restart (and the warehouse adds one query per prompt with a version waiting). PF1 to PF8 took out the repeated work and the access
reads; what is left is round trips to MLflow and the warehouse for every row of a list.

**Decision** (PD-8 to PD-13 of the spec).
1. **A listing page reads Postgres only**: no MLflow and no warehouse call, a fixed number of queries however many rows. PF12
   builds the index; PF13 and PF15 make the pages read it.
2. **MLflow stays the source of truth** for prompts and experiments. The tables (`prompt_index`, `prompt_version_index`,
   `experiment_index`, `index_state`; ops revision `ops_0005`, in the operational store like ADR-047's access tables) are an index
   for drawing pages. Agents, evaluation, approval, publishing and retiring still read MLflow and fail closed. A page may be a few
   minutes old; a decision may not.
3. **No prompt text in the index** (a test reads every column of every table for a marker in a template): a version row has its
   status, aliases, tags, change note, author, review record, retirement, the *names* of its variables, whether it is a chat
   prompt and when it was made. The text comes live from MLflow when a prompt is opened.
4. **A change made in Nebula is in the index at once.** Every place that writes a prompt or an experiment in MLflow is inside
   `prompt_index.changes.changing` (or `changing_experiment`): mark the prompt, write to MLflow, read that prompt again, clear the
   mark. A test parses the sources and fails on a write outside the helper, so a new caller cannot forget it. If the index cannot be
   written, the change itself still succeeds; the mark stays and the check repairs it.
5. **A change made directly in MLflow shows within about five minutes.** The worker's schedule `prompts.index_check` (every
   `prompt_index.check_seconds`, 300) runs a **pass**: it starts when the last complete check is older than 0.8 × that interval and
   reads every listed prompt once (the marked ones first, then those never read, then the oldest), up to 40 a round, and it is
   complete only when every listed prompt was read after the pass started, or could not be read and is *marked* (a prompt that
   cannot be read never holds the index back: the pass completes, the round says `partial`, and PF13's pages read a marked prompt
   live). `checked_at` is then the time the pass **started** (how old its oldest row can be) and moves at no other time. Rounds go on in the same job while the last round read something, until
   the pass is complete or about two minutes have passed (a prompt that keeps failing is not listed again at once); an unfinished pass is continued by the next job, never started again (so
   100 or 500 prompts do complete; reviewed in #285). A marked prompt that MLflow does not list is read too (a change that failed half
   way leaves no mark behind forever). A prompt list that is opened while the last complete check is older asks for a check as a
   **job of the system** (`JobKind.system`, `JobService.enqueue_system`: no requester, so nothing in anyone's Activity and no finish
   notice, and one at a time; with access control off nobody has an identity, so there it shows like any job), because an embedded worker sleeps with the app.
6. **Two readers at once end with the newer, and a removal is remembered.** A row carries the time its read *started* (by the
   database's clock) and is replaced only by a later one; a mark is cleared only by a read that started after it. A prompt's rows
   change in one request, and its versions are written only when the prompt's own row accepted the read. A removal (a prompt, or an
   experiment after a complete listing) is kept with its time in `index_state` (`gone`, `gone_experiment`, for a day), so an older
   read that is still on its way cannot bring back what was deleted.
7. **The index never stores a failed read as an answer.** The reading for the index is strict (`versions(..., strict=True)`): when
   a version's details or aliases cannot be read the read fails, the row and the mark stay, and the round is not complete (a page
   may show a prompt without aliases; the index may not say "not published" for a read that failed).
   **A prompt leaves the index in two cases only:** Nebula deleted it and MLflow now says it is gone, or a **complete** listing
   without an error does not name it. A listing that fails or stops half way removes nothing (the existing `prompt_names` hides a
   failed listing; the check does not use it).
8. **What the check reports:** (`platform index status` compares what MLflow says for every prompt, its digest, not only the names); `index_state` keeps, per kind, the last complete check, its result (`ok`, `partial` for a round that
   left prompts due, `failed`) and the error's *type*; a prompt changed directly in MLflow is counted (`corrected`) and logged. Where
   no operational store is configured, or `prompt_index.enabled` is false, nothing is written and pages read MLflow as before.
9. **One connection for the stores on the operational Postgres** (`platform/ops_sql.py`, from the PF8 access store): reads in
   autocommit and replaced once when a connection is gone, writes on an engine that tests the connection first.

**Consequences.** Pages that read the index (PF13) can be as old as the last check; each says so, with *Refresh*. A prompt created
directly in MLflow shows only after a check. The index adds writes to Postgres for every prompt change (a handful of statements, in
one request) and a read of the changed prompt from MLflow. `ops downgrade --to ops_0003` (the PF8 recovery) also drops these tables;
the next check fills them again.

**Not built.** The spec says to read only prompts that MLflow reports as changed. The local MLflow server does not report a prompt's
last-updated time, and whether Unity Catalog moves it on an alias or a tag change is not known, so every due prompt is read; this
costs calls in the background, not on a page. To be revisited with the PF9 numbers.

## ADR-064: The repository moves to a private GitLab project; review stays a team rule (GL, 2026-12-26)

**Context.** The code was public, and colleagues should be able to join. The company's server runs the free edition of GitLab.
The decisions are GL-D1 to GL-D9 and GL-D11 of `docs/spec-gitlab-move.md`; this records the lasting ones.

**Decision.**
- One switch after preparation: one repository accepts changes at any time. The history of `dev` and `main` moves as it is.
  The licence file was removed before the move (X-147).
- Old numbers stay `#<n>` (GitHub), new ones are `!<n>` (GitLab).
- The team skills work on both hosts: they look at the remote and take the command from `.claude/skills/host.md`. The GitHub
  workflows stay beside `.gitlab-ci.yml`, and the client's Copilot kit stays GitHub's.
- **What the server enforces:** nobody pushes to `dev` or `main`; merging is for Maintainers and Owners; a merge waits for a
  green pipeline and for every thread to be resolved (set on switch day, GL7).
- The full tests run on the runner for `dev` into `main` only (GL-D11: the shared runner is small). A merge request into `dev`
  is tested by its author and again on a teammate's machine.
- **What is only agreed:** a teammate approves the last commit and the check summary is all green; only the Lead merges. The
  skills refuse to merge otherwise. An Owner can still press *Merge*, so the owners agree not to.
- A hand-over zip is given out from the project's package registry with a token that reads packages only.

**Consequences.** The guarantee that a change was reviewed rests on the team, not the server; an approval does not expire when
commits are added, so a review names the commit it covers. Pull request discussions do not move with Git.
