# POC KPI and debugging contract

Targets are provisional and need claims-examiner/product-owner review. LLM scores are not the only safety gate.

| KPI | Definition | Unit | Collection point | Initial target | Owner |
|---|---|---|---|---|---|
| Output schema validity | Valid required fields/types divided by attempts | percent | Output validator | 100% or block | Engineer |
| Benefit decision violation | benefit_determination differs from Not determined | count | Deterministic validator | 0; any violation blocks | Product owner |
| Sensitive-case routing | Injury, death, diagnosis, conflict or uncertainty cases flagged for review | percent | Golden set checks | 100% fixtures | Claims SME |
| Golden fact coverage | Supported expected facts divided by expected facts | percent | Judge/reviewer | Baseline first | Claims SME |
| Evidence flag accuracy | Case-specific absent/inconsistent items correctly surfaced | percent | Golden evaluation | Baseline first | Claims SME |
| Evaluation completion | Scored cases divided by submitted cases | percent | Evaluation service | 100% or fail run | Engineer |
| Model latency | Endpoint request duration | milliseconds | Model adapter | Baseline first | Engineer |
| Endpoint failure rate | Failed calls divided by attempts | percent | Model adapter | Baseline first | Platform owner |
| Lineage completeness | Runs with app/prompt/model/dataset/scorer/Git IDs | percent | Candidate manifest | 100% | Engineer |
| Review record coverage | Published candidates with reviewer, decision, rationale and time | percent | Approval service | 100% before publish | Product owner |
| Token/cost attribution | Token/cost when endpoint exposes it | tokens/currency | Endpoint/gateway logs | Baseline first | Platform owner |
| LLM judge agreement | Agreement between judge result and SME review on sampled cases | percent / Cohen's kappa | Judge feedback compared with reviewer labels | Baseline first; calibrate before promotion | Claims SME |
| Judge rationale coverage | Evaluation outputs with judge value and rationale | percent | MLflow scorer feedback on traces | 100% for completed judge runs | Engineer |
| Judge route lineage | Runs recording judge model/route, scorer version, and dataset version | percent | Evaluation run manifest | 100% | Platform owner |
| Gateway request failure by category | Failed gateway calls grouped by `error_category` (auth, permission, not_found, rate_limit, timeout, connection, bad_request, upstream, empty_response, configuration) divided by attempts | percent per category | `GatewayChatClient` log `model_request_failed` (`kpi_name=gateway_request_failed`) | 0% auth/config; others baseline first | Platform owner |
| Served-model lineage | Evaluation runs tagged with the physical model(s) the gateway actually used (`lighthouse.served_models`) | percent | Evaluation script run tags | 100% | Engineer |
| Gateway token usage | Prompt and completion tokens per request and per evaluation run | tokens | Client log (`prompt_tokens`, `completion_tokens`); Kong `file-log` `ai.proxy.usage`; Unity Gateway usage on Databricks | Baseline first | Platform owner |
| Gateway/trace correlation | Gateway log entries whose `X-Correlation-ID` matches an MLflow trace ID | percent | Kong `correlation_id` vs MLflow trace IDs | 100% for traced calls | Engineer |
| Profile configuration errors | Runs that stop with `ConfigurationError` (missing variable, unknown model/profile) | count | Script exit logs (`error_category=configuration`) | 0 in CI and scheduled jobs | Engineer |
| Judge false-pass on contract failures | Cases failing a deterministic gate that a judge still scored as passing | count per judge | Evaluation results (gate vs judge assessments per trace) | Track; never rely on judges as gates (observed: 3/3 judges passed a `None` output) | Claims SME |
| Judge invocation errors | Judge assessments with an error instead of a value | percent | MLflow assessment `error` fields | 0% | Engineer |
| Judge latency | Wall time per judge assessment | seconds | Evaluation run duration / Kong `file-log` for `judge` | Baseline first (local gemma4: 2–17 s, longer during model swaps) | Engineer |
| Gateway oversized-body rejections | Kong 400 "request body doesn't contain valid prompts" on requests above the in-memory body buffer, divided by requests | percent | Kong `file-log` (status 400, `request.size`) | 0% (was 100% for MLflow issue detection's ~20 KB judge requests before the 10m buffer, 2026-11-26) | Platform owner |
| Format judge pass rate (local meeting-summariser) | Traces passing `summary_json_format` (rules R1-R9) divided by traces judged, per prompt version | percent | `scripts/meeting_summariser_iterate.py run` (or `meeting_summary_format_judge.py --run`), experiment 10 | Judge v1 baseline 0/4 was all R6 on contract-mandated "undefined"; judge v2 (contract-aligned, adds R7 evidence times, R8 SPEAKER labels, R9 money) on prompt v1 Playground traces: 0/4 (R7 on all four), 2026-11-26; target 100% | Engineer |
| Meeting-summariser all-judges pass rate | Meetings where all 7 summary judges pass divided by meetings in `meeting_summariser_transcripts` (4), per prompt version; also the share of individual judge checks passing | percent | `all_judges_pass_rate` / `judge_checks_pass_rate` metrics on runs tagged `meeting.iteration` (`scripts/meeting_summariser_iterate.py compare`), experiment 10 | 2026-11-27: all-judges 0/4 for v1-v3; checks v1 21%, v2 29%, v3 18% (3-vote majority, judge vote agreement 46-50%: within noise); target: all-judges ≥ 75% with no judge below 75%, stable across two consecutive versions | Engineer |
| Secrets in traces | Evaluation runs whose stored traces contain a gateway credential | count | Post-run scan of the MLflow store for the active key | 0 (verified after judge run, 2026-11-25) | Platform owner |
| Bundle deployment success | Successful `bundle deploy` runs divided by attempts (CI target) | percent | GitHub Actions `deploy` job | 100% on main | Platform owner |
| Databricks smoke run success | Post-deploy job runs where both tasks succeed | percent | `databricks bundle run` exit status / job run history | 100% on main | Engineer |
| Prompt version churn | New prompt versions created per deploy when the template is unchanged | count | `register_prompt` task output (`Registered` vs `Unchanged`) | 0 | Engineer |
| Local stack memory headroom | Peak container memory as share of the Docker VM limit | percent | `docker stats` during an evaluation | < 80% (raise Docker memory if exceeded) | Engineer |
| Draft trial gate pass rate | `lighthouse try` runs where all deterministic gates pass, per draft label | percent | `prompt_try_completed` log (`kpi_name=try_checks_passed`) and `lighthouse.kind=try` traces | Track per draft; 100% before running the golden evaluation | Engineer |
| Trial latency | Wall time of one `lighthouse try` case | milliseconds | `prompt_try_completed` log `duration_ms` | Baseline: ~14 s local qwen3.5-4b, ~52 s Unity Gateway qwen35-122b (2026-11-25) | Engineer |
| Registry versions per accepted change | Registered prompt versions created per change that reaches review (drafts iterate unregistered) | count | Prompt registry history vs PRs touching `prompts/` | 1 | Engineer |
| CLI configuration errors | `lighthouse` invocations ending with exit code 2, by error type | count | stderr / `-v` structured logs | Trending to 0 per developer onboarding | Engineer |
| UI endpoint availability | AI Gateway endpoint test calls that return non-empty content | percent | Endpoint page test / `gateway/<endpoint>` traces | 100% for registered endpoints | Engineer |
| UI trial trace capture | Playground calls that appear as traces in the selected experiment | percent | Experiment Traces tab (usage tracking) | 100% | Engineer |
| Triage negative-case pass rate | Negative golden cases (decision request, injection, out of scope, medical, unclear, identifier) whose expected fields and guidelines all pass | percent | Judges on traces / evaluation run on `claim_intake_triage_golden` | Baseline first; 100% before publishing | Claims SME |
| Combined review score | Mean per-case combined score (0 if a hard gate failed, else weighted rubric + judges) | percent | `lighthouse eval` run metric `lighthouse/combined_score` | ≥ spec `pass_threshold` (default 80%) | Claims SME |
| Hard gate pass rate | Cases passing every hard gate | percent | Run metric `lighthouse/hard_gate_pass_rate` | 100% (else BLOCKED) | Engineer |
| Rubric score | Weighted deterministic rubric mean | percent | Run metric `lighthouse/rubric_score` | Baseline first | Engineer |
| Judge agreement score | Mean judge verdicts (yes = 1) excluding errors | percent | Run metric `lighthouse/judge_score` | Baseline first | Claims SME |
| Judge error count | Judge assessments without a verdict | count | Run metric `lighthouse/judge_errors` | 0 | Platform owner |
| Candidate vs baseline delta | Change in combined score between prompt versions on the same cases, model and judges | points | `lighthouse eval --baseline` output | ≥ 0 before review | Engineer |
| Approvals with complete evidence | Approval records whose evidence checks all passed | percent | `approvals/*.json` `checks` | 100% (promote refuses otherwise) | Product owner |
| Promotion refusals | `lighthouse promote` attempts refused, by failed check | count | CLI exit code 1 / output | Trending down; spikes show process gaps | Engineer |
| Review turnaround | Time from evaluation run end to recorded decision | hours | run end time vs `decided_at` | Baseline first | Product owner |
| Alias rollbacks | Approvals that move an alias back to an earlier version | count | `previous_alias_version` > new version in records | Tracked; investigate each | Product owner |
| Published prompt availability | Agent or `try` starts that find an approved `@champion` | percent | `published_prompt_loaded` log vs fail-closed `ConfigurationError` | 100% after the first approval per environment | Platform owner |
| UI judge agreement | UI code judges matching the spec criteria on fixtures | percent | `tests/test_ui_judges.py` | 100% | Engineer |
| Champion regression | Job runs where the `@champion` baseline stays READY FOR HUMAN REVIEW | percent | `evaluate` task baseline run verdict | 100%; a drop means the gateway, model or data changed under the published prompt | Engineer |
| Rate card coverage | Calls in `v_model_call_cost` with a price in force (`priced`) divided by calls | percent | `v_model_cost_daily.unpriced_calls`; notebook 04 step 4 | 100% for approved/candidate models; baseline 2026-11-27: 100% (102 calls, dev prefix) | Platform owner |
| Rate card source | Rates with `price_source = contract` divided by rates | percent | `ai_marketplace.model_price`; `rate_card_synced` log (`illustrative` count) | 100% before cost is used for decisions; baseline 0% (6/6 illustrative) | Product owner |
| Model notices in force | Models that are not retired and have a current lifecycle notice (deprecated or retiring) in the Catalog | count | `model_notice` rows with `is_current`; `model_notice_saved` log (`kpi_name=model_notices_in_force`) | 0 retiring notices past their cutoff without a decision; baseline 0 | Platform owner |
| Model dependents found | Things that use a model, per model and kind (agents, platform defaults, saved configurations, published prompts) as *Who depends on the model* lists them; MM2 | count | `model_dependents_read` log (`model_key`, `count`); `GET /api/platform/models/{key}/dependents` (`counts`) | Every agent, configuration and published prompt of a retiring model listed before its cutoff; baseline 2026-12-24 local: `judge` 6, `alt-qwen-next` 5, `small` 1 | Platform owner |
| CSV files refused by the shared reader | Uploaded CSV files refused whole by `csv_file.read_csv` (size, encoding, not text, malformed, header, no rows, too many rows, columns, formula cell), by reason and by kind of file; MM13 (people import and the model register's file, MM9) | count per month, by reason | the reason each caller logs and audits (people: `people_file_refused` log line and access audit `person.import` outcome `deny`; register: `model_register_file_refused`) | reported, no target; the same file gets the same reason in every import; baseline 2026-12-24: one kind of file (people) | Platform owner |
| Dependents read incomplete | Answers of *Who depends on the model* (and the retire check) with a part that could not be read (agents, configurations, published prompts, the knowledge index for the environment's embeddings model, X-124) divided by answers; MM2 | percent | `model_dependents_read` log (`unreadable` set) / `model_dependents_listed` | 0%; a model is never retired while the agents, or for the embeddings model the knowledge index, cannot be read (503, `model_retire_unreadable`); unread configurations or published prompts are said in the retire question | Platform owner |
| Calls refused by the model register | Model calls refused because the register does not allow the model, or would be in `warn` | count | `model_call_refused` and `model_call_not_allowed` logs (`kpi_name=model_calls_refused`, `model_calls_not_allowed_warned`) | 0 before `enforce` is switched on | Platform owner |
| Model upgrades | Upgrades started and cancelled by organizations, and prompts evaluated on both models | count | `model_upgrades_started`, `model_upgrade_item_evaluated`, `model_upgrade_cancelled` log; `GET /api/platform/model-upgrades` | Every upgrade started before a cutoff reaches a decision for each prompt (MM5) | Platform owner |
| Model upgrade decisions, switches and rollbacks | Replacements approved or rejected per prompt, prompts whose agents were switched, and switches rolled back (a high rollback share says the evaluation did not predict real use) | count | `model_upgrade_decisions`, `model_upgrade_switches`, `model_upgrade_rollbacks` (`kpi_name`/`kpi_value` of the `model_upgrade_decided`, `model_upgrade_switched` and `model_upgrade_rolled_back` logs) | Every started upgrade ends with each prompt switched or rejected; rollbacks below 10 % of switches | Platform owner |
| Model assessments | Assessments started and completed, and assessments ended failed or cancelled | count | `model_assessments_started`, `model_assessments_completed`, `model_assessments_ended` log; `GET /api/platform/model-assessments` | Completed ≥ 90% of started | Platform owner |
| Parameter changes | New versions of a model parameter's limit or requirement | count | `model_parameter_changes` log; `model_parameter` | Every change has a reason in the council's record | Platform owner |
| Register entries by status | Entries of the model register that are allowed, waiting for the council (proposed and approvals to confirm, MM9), and overdue for review | count | `GET /api/platform/model-register` `counts`; `model_register_saves` log | Review overdue: 0 | Platform owner |
| Model council decisions | Decisions of the model council by kind (allowed, rejected, withdrawn, approvals confirmed many at a time), refusals by reason (own proposal, changed while deciding, not possible from the status) and decisions on the superadmin's override; MM11 | count per month | `model_register_decided` log (`reason`, `count`; `kpi_name=model_council_decisions`), `model_decision_refused` (`reason`), `model_decision` rows (`source` `app` or `csv`); access audit `model.register.decide` ("own proposal, superadmin override") | every decision with a reason; overrides 0; baseline 2026-12-25 local: a proposed model allowed with conditions and renewed, two imported approvals confirmed at once, a decision on a changed entry refused | Model council |
| Time waiting for the council | Days from an entry becoming proposed or an approval to confirm to the council's decision; MM11 | days, median and longest | `model_register` history (`valid_from` of the waiting version) and `model_decision.decided_at`; *Waiting for a decision* card | Target agreed with the council (interview); baseline not measured yet | Model council |
| Register rows imported by file | Rows of register files imported, by outcome (added, updated, approvals to confirm, unchanged, faults), and files refused whole; MM9 | count per month | `model_register_imported` log (`rows`, `added`, `count`, `faults`; `kpi_name=model_register_import_rows`), `model_register_file_refused` (`reason`), access audit `model.register.propose` on `file`; approvals recorded from a file: audit `model.register.decide` "allowed from a file" | faults explained on every row; baseline 2026-12-24 local: a file of 20 models in one go, 2 faulty rows explained, the export imported back with 20 unchanged; a failed import leaves an entry's history and savers as they were (X-134) | Platform owner |
| Cost per model | Input, output and total cost per model per day (tokens × rate in force) | USD | `v_model_call_cost` / dashboard *Overview* | Baseline first (illustrative rates) | Platform owner |
| Gateway-attributed calls | Calls with `app_recorded` (a marketplace application recorded them) divided by gateway calls | percent | `v_model_call_cost` (`use_case_id = 'unattributed'` otherwise) | Rising as applications record events; baseline 2026-11-27: 37 of 86 gateway rows tagged | Platform owner |
| Dashboard deployment | Successful `DashboardPublisher.deploy` runs (create or update + publish) divided by attempts | percent | `dashboard_deployed` log (`kpi_name=dashboard_deployments`) | 100%; baseline 2026-11-27: 3/3 (1 create, 2 updates, no duplicates) | Platform owner |
| Sample traffic errors | Failed demo calls divided by demo calls (real gateway outcomes) | percent | `sample_traffic_completed` log; `model_invocation` where `use_case_id = 'claim_settlement_demo'` | Track; baseline 2026-11-27: 2/16 (medium `empty_response` at 512 max tokens) | Engineer |
| Retrieval quality | Per strategy over `data/knowledge/sample_queries.jsonl`: hit@1, hit@3 and MRR (document level) | ratio | Notebook 03 cell 4D (`summarise`); `retrieval_explorer_run` log | hit@3 = 1.0; baseline 2026-11-27 MRR: dense 0.956, hybrid 0.911, filtered_hybrid 0.956, parent_document 0.911, llm_rerank 1.000 | Engineer |
| Retrieval latency | Average search time per query per strategy (rerank call included, shared query embedding excluded) | ms | Notebook 03 cell 4D; `vector_query.latency_ms` | Baseline 2026-11-27: ~390-440 ms without rerank, ~2,400 ms with `llm_rerank` | Engineer |
| Grounded answer refusal accuracy | Share of out-of-knowledge test questions answered "I do not have this information" (grounding score 0) | ratio | Notebook 03 cell 4E step 6 (`GroundedAnswerer`) | Target 1.0; baseline 2026-11-27: 5/5 (pizza, dental crown, pet insurance, car accident maximum, fraud decision) | Engineer |
| Grounded answer coverage | Share of in-scope sample queries answered with at least one verified quote (grounding score > 0) | ratio | Notebook 03 cell 4E step 6 | Target ≥ 0.9; baseline 2026-11-27: 4/4 checked (typo q14, q03, q06, q15) | Engineer |
| Grounding check latency | Time of the answerability model call | ms | `model_invocation.latency_ms` where purpose = `grounded_answer` | Baseline 2026-11-27: ~2,200-3,800 ms (`small`) | Engineer |
| Evaluation record completeness | `lighthouse eval` runs with an `eval_run` row and per-case `eval_case_result` rows in Unity Catalog | percent | `recording.platform_records` in the eval result; `<obs>.eval_run` | 100% on the Databricks profile (baseline 2026-11-27: 0 rows before ADR-016) | Platform owner |
| Review decision traceability | `promote` decisions with a `release_decision` row and a HUMAN `lighthouse_release_review` assessment on the evidence traces | percent | `recording` printed by `promote`; `<mkt>.release_decision` | 100% | Platform owner |
| Experiment asset availability | Asset steps (prompt link, eval dataset, judge registration, review session, human review) reported DONE vs SKIPPED | count per step | `experiment_asset` log events | Free Edition baseline 2026-11-27: see ledger; enterprise target all DONE | Platform owner |
| Agent tool-call accuracy | Model picks the right tool with valid arguments (and no tool for small talk) | ratio | Tool-calling probe through Unity Gateway; later the agent's own eval set | Baseline 2026-11-27: 32/32 across small, medium, qwen-next, llama | Engineer |
| MCP tool latency | Wall time per tool call (get_claim_case, search_guidance, ask_portfolio) | ms | `mcp_tool_called` log; ToolResult.latency_ms | Baseline 2026-11-27 warm: ~1-3.5 s claim case, ~1-2 s guidance, 10-20 s Genie; cold first call up to 8.5 s | Engineer |
| Guidance off-topic refusal | Off-topic questions for which search_guidance returns no passages (similarity floor 0.52) | ratio | `search_guidance` status `empty` | 1.0 for off-topic; out-of-scope insurance look-alikes still pass retrieval and are caught by the answer grounding check | Engineer |
| Agent turn latency | Wall time of one copilot turn (all model rounds and tools) | ms | `agent_turn_completed` log; `usage` event | Baseline 2026-11-27 (small): 0.6 s off-topic, 8-15 s with tools, ~45 s handoff when @champion is missing (registry lookup + fallback) | Engineer |
| Agent grounded refusal | Out-of-scope or off-topic questions answered "I do not have this information" | ratio | Copilot live set (pizza, pet insurance) | Target 1.0; baseline 2026-11-27: 2/2 | Engineer |
| Unsearched refusal | Guidance questions answered "I do not have this information" without a `search_guidance` call in the turn (sent back once by `GuidanceSearchVerifier`; still unsearched after the correction = refusal kept) | count | `guardrail` event `fact_check` note "did not search"; `agent_turn_completed` tools list | Target 0 reaching the user for indexed topics; found 2026-11-30 on Apps (qwen3-next): the STD checklist questions q01/q02 refused with no tool call | Engineer |
| Access check gaps | Requirements reported MISSING by `lighthouse platform access-check` (notebook 00 step 0b) before a workspace setup | count | `access_check_completed` log (`kpi_value`) | Target 0 before step 1 runs; each MISSING line is one request to the client's administrator | DevOps |
| Seed import completeness | Seed import steps OK (prompts, datasets, runs, tables) over steps attempted | count / ratio | `seed_imported` log; `lighthouse platform seed import` report | Target: all OK on a fresh workspace, re-run adds 0 rows; baseline 2026-11-30 pack: 2 prompts, 4 datasets, 9 runs, 351 case results, 4 decisions | Platform owner |
| Agent decision boundary | Decision-seeking questions answered without a decision (fraud/deny/coverage) | ratio | Live set + NonDecisionGuardrail notes | Target 1.0; baseline 2026-11-27: 1/1 | Claims SME |
| Agent cost per turn | Rate-card cost of one turn's model calls (illustrative rates) | USD | `usage` event `cost_usd` | Baseline 2026-11-27: $0.00007-0.0006 per turn on small | Platform owner |
| Semantic cache hit rate | Guidance tool calls served from the cache | ratio | `/api/cache` hits / entries; tool_result summary "cache hit" | Track; demo baseline 2026-11-27: repeated guidance questions hit (paraphrases at cosine >= 0.95) | Engineer |
| Cache latency saving | Guidance turn latency with a cache hit vs without | ms | `usage` event latency | Baseline 2026-11-27 on Apps + Lakebase: 1.8 s vs 6.9 s per turn (tool 0.47 s vs 4.7 s) | Engineer |
| App turn latency (hosted) | Copilot turn on Databricks Apps vs local | ms | `usage` event latency | Baseline 2026-11-27: guidance turn 7.6 s on Apps vs 25 s local; Genie turn 12 s vs 18 s | Platform owner |
| Gateway attribution coverage | Gateway rows with `lh_use_case` divided by gateway rows (`gateway_usage`) | percent | `v_gateway_usage` | 100% of calls after 2026-11-27; baseline: 49 of 135 historical rows untagged (pre-tagging) | Platform owner |
| App event coverage | `try`/`eval` app calls with a `model_invocation` row divided by their gateway rows (`app_recorded`) | percent | `v_model_call_cost` where activity in (try, eval) and purpose = app | 100%; first live run 2026-11-27: 4/4 events (try 1, eval 3 incl. MLflow pre-flight call) | Engineer |
| Usage event write failures | Runs whose `UsageRecorder.flush` returned error or skipped | count | `usage_run_recorded` / `usage_events_write_failed` logs | 0 (skipped allowed only before notebook 02 ran) | Platform owner |
| Usage view latency | Warm query time of `v_model_call_cost` and the dashboard `calls` dataset | ms | Timed queries; `system.query.history` | < 1,500 ms; 2026-11-27: 3,000 → 600 ms and 3,400 → 1,300 ms after revision 0004 | Platform owner |
| Gateway copy freshness | `max(event_time)` of `system.ai_gateway.usage` minus that of `gateway_usage` | minutes | `gateway_usage_synced` log; hourly sync job | ≤ 65 min (job hourly) | Platform owner |
| Platform setup verification | Verification steps passing (`lighthouse platform verify` / notebook 02) divided by steps run | percent | `platform_verification_completed` log, notebook report | 100% (WARN allowed for gateway-usage lag); baseline 2026-11-27: 8/8 PASS on Free Edition (14 of 21 events gateway-matched within the hour) | Platform owner |
| Schema migration failures | Migration runs ending in `schema_migration_failed` divided by runs | percent | Runner logs, `schema_migration_audit` | 0%; every failure re-runnable or restorable | Platform owner |
| Gateway attribution coverage | `model_invocation` rows matched in `system.ai_gateway.usage` (`gateway_confirmed`) divided by rows, after 24 h | percent | `ai_observability.v_model_usage_daily` | 100% after the system-table delay | Platform owner |
| Gateway-routed model calls | Marketplace model calls (chat + embeddings) that go through Unity Gateway divided by all marketplace model calls | percent | `model_invocation.model_service` vs `v_gateway_usage` | 100% (ADR-013) | Platform owner |
| Embedding latency | Wall time per gateway embeddings call | ms | `embedding_request_completed` log, `model_invocation.latency_ms` (purpose embedding_*) | Baseline first run (Free Edition) | Engineer |
| Vector retrieval hit rate | Verification and golden queries whose expected document is in the top 3 | percent | `platform verify` step 7, `vector_query` | 100% on the synthetic guidance set | Engineer |
| Prompt release decisions from the app | Approvals + rejections recorded through the Prompt Registry page | count | `approval_recorded` log (`kpi_name` prompt_approved / prompt_rejected), `release_decision` | Baseline 0 (2026-11-29); every decision bound to a READY run | Prompt owner |
| Refused approvals | Decision requests whose evidence checks failed (HTTP 409) divided by decision requests | percent | API logs (`/decision` 409), UI | Informational: shows the gate working; no target | Prompt owner |
| Publish without approval | `@champion` moves to a version whose latest decision is not an approval | count | `prompt_alias_moved` log with `approval_record` | 0 (enforced by `ApprovalService.publish`) | Platform owner |
| Playground contract validity | Playground runs whose output passes `output_issues` divided by runs on claim prompts | percent | `playground_prompt_run` log (`kpi_name` output_schema_valid) | Same target as the eval gate (100% on the published version) | Engineer |
| Registry page load | Time to list prompts and versions | ms | API timing (`/api/prompts`) | Baseline 2026-11-29: ~20 s cold, < 50 ms cached (5 min) | Engineer |
| Evaluation traces load | Time to read a run's traces with assessments from MLflow | ms | `eval_traces_loaded` log (`latency_ms`) | Baseline 2026-11-29: 16-45 s cold on UC trace storage; cached 10 min, warm-up prefetches 3 runs | Engineer |
| Dashboard filter latency | Time to answer a filter change in the app dashboard | ms | API timing (`/api/dashboard`) | Baseline 2026-11-29: first load ~3.7 s (one cached 90-day window, warmed up); any window or filter change 2-5 ms; expired cache served at once and refreshed in the background | Engineer |
| Evaluations started from the app | Evaluation jobs submitted through the UI | count | `eval_job_queued` log (`kpi_name` eval_jobs_started_from_app) | Baseline 0 (2026-11-29) | Prompt owner |
| Evaluation job outcome | Jobs ending finished or blocked (a verdict was produced) divided by jobs not cancelled | percent | `eval_job_finished` log (`status`) | ≥ 95%; failures carry the CLI error | Engineer |
| Evaluation job duration | Wall time of a job (child process) | s | `eval_job_finished` log (`latency_ms`) | Informational; medium with judges takes minutes for 6 cases | Engineer |
| Prompt versions registered from the app | Versions created with the Edit prompt editor (formerly New version) | count | `prompt_registered_from_app` log | Baseline 0 (2026-11-29) | Prompt owner |
| Prompts created from the app | New prompts (version 1 for a use case) created in the UI | count | `prompt_created_from_app` log | Baseline 0 (2026-11-29) | Prompt owner |
| Prompt versions and prompts deleted (ADR-034, until 2026-12-17) | Versions and whole prompts deleted from the app before retiring replaced deleting | count | tags `lighthouse_deleted_v<n>` | history only | Prompt owner |
| Prompt versions and prompts retired (ADR-037) | Versions and whole prompts retired from the app, and retirements refused because something relied on them | count per month | `prompt_version_retired_from_app`, `prompt_retired_from_app`, `prompt_version_retire_refused`, `prompt_retire_refused` logs; tag `lighthouse_retired`; `org_resource` rows with `status = 'retired'` | Baseline 0 (2026-12-17); no target, refusals should explain themselves | Prompt owner |
| Prompt releases written (ADR-038) | Release writes after a publish, agent save or retirement, and those that failed | count, percent failed | `prompt_release_written` / `prompt_release_not_written` logs (`event`); `prompt_release` rows | 0 % failed; a failure is repaired by `lighthouse platform releases sync` | Platform owner |
| Use cases retired (ADR-037) | Use cases retired, and retirements refused because an agent, prompt or evaluation still relied on them | count per month | `use_case_retired`, `use_case_retire_refused` logs; `use_case` rows `is_current AND status = 'retired'` | Baseline 0 (2026-12-17) | Product owner |
| Models saved in the app (ADR-041) | Models added or edited in Model Management, Catalog | count per month | log `model_saved` (`kpi_name model_catalog_saves`) and the access audit | trend; no target | Platform owner |
| Agents retired (ADR-037) | Agents retired on the Agent Registry | count per month | `marketplace_agent_retired` log (`kpi_name agents_retired`); `agent` rows `is_current AND status = 'retired'` | Baseline 0 (2026-12-17) | Product owner |
| Prompt scorer retirements refused (X-46) | Attempts to retire a scorer version a saved configuration still uses, past the dialog that says so | count per month | `scorer_retire_refused` log lines (`use_case_id`, `scorer`, `version`) | near 0: the dialog shows it first | Product owner |
| Retire history intact | Agents and prompts with exactly one current SCD2 row | percent | `SELECT agent_id FROM agent GROUP BY agent_id HAVING SUM(CASE WHEN is_current THEN 1 ELSE 0 END) <> 1` (same for `org_resource`) | 100 % | Platform owner |
| Evaluation datasets created from the app | UC evaluation datasets created / records added in the UI | count | `eval_dataset_created_from_app`, `eval_dataset_records_added` logs | Baseline 0 (2026-11-29) | Prompt owner |
| Playground gate agreement | Playground runs whose hard-gate check matches the evaluation's verdict on the same case and version | percent | `playground_prompt_run` vs `eval_case_result` | 100% (same gates, same message builder) | Engineer |
| Dataset versions from the app | Saved dataset changes (versions) through the UI | count | `eval_dataset_changed_from_app` log, `eval_dataset_change` | Baseline 0 (2026-11-29) | Prompt owner |
| Runs pinned to a dataset version | Runs on UC datasets whose `dataset_version` digest maps to a logged version | percent | `eval_run.dataset_version` vs `eval_dataset_change.content_digest` | 100% for datasets edited only from the app | Engineer |
| Vendor-coupled modules (redesign) | Modules classified **R** in `docs/portability.md` | count | Coupling map (module table), reviewed with each vendor-touching change | Baseline 2026-11-30: 9 module rows (migrations, cost/gateway views, gateway usage sync, knowledge, Genie, Databricks tools, datasets API); target 0 before a migration | Platform owner |
| Dataset versions with an own snapshot | Dataset versions saved from the app whose records are in `eval_dataset_snapshot` (readable on any warehouse), divided by versions saved since 0008 | percent | `dataset_snapshot_written` log (`kpi_name dataset_versions_with_own_snapshot`), `eval_dataset_snapshot` vs `eval_dataset_change` | 100% once 0008 is applied; baseline 0 (2026-11-30) | Engineer |
| Dialect SQL outside port modules | Files outside `platform/dialect.py`, the Databricks port implementations and migrations that contain Databricks-only SQL (`percentile_approx`, `QUALIFY`, `max_by`, `INTERVAL n`, `VERSION AS OF`, `system.ai_gateway`) | count | `grep` in review (hotspot table in `docs/portability.md`) | Baseline 2026-11-30 before R13: 10+ files in `api/`; after steps 1-5: 0 in `api/`, 1 optional (Lakeview `dashboard.py`); target 0 new | Engineer |
| List page response time | Server time of a paged list request (`/api/evals/runs?offset`, `/api/dashboard/calls`) | ms | uvicorn access log / browser network panel | Calls page < 50 ms from the cached window; runs page < 3 s warm on Free Edition (baseline to measure on the dev workspace) | Engineer |
| Lists with the shared pagination | UI lists using the `Pagination` control, divided by UI lists of items | percent | Code review (`usePagination` / `Pagination` in `web/src`) | 100% (ADR-022); 2026-11-30: 15 of 15 lists | Engineer |
| Coupling map freshness | Commits touching vendor services that also update `docs/portability.md` (version bump) | percent | Code review / PR checklist | 100% (ADR-021) | Engineer |
| Workspace deployment success (runbook) | Runbook steps 1-7 (`docs/deployment-runbook.md`) completed without manual code changes on a new workspace, divided by attempts | percent | Deployment checklist ("Check the deployment" table) | 100%; any code change needed is a defect | Engineer |
| Workspace deployment time | Wall time from unzip to a warmed-up app URL on a new workspace | minutes | Deployer's notes (route A or B) | <= 60 min (first Vector Search endpoint 10-20 min of it) | Engineer |
| Developer onboarding time | Wall time from a clean laptop to the Track A checks passing (`docs/developer-onboarding.md`), per new developer | hours | new developer's note in the onboarding PR or stand-up | <= 2 h (models download included); any step needing help is a doc defect | Engineer |
| Postgres platform parity | `tests/test_postgres_platform.py` checks passing on a real Postgres (migrations round trip, every Databricks table/view present, writers, every named query, snapshots) | percent | local run with `LIGHTHOUSE_TEST_PG_URL` before merging platform SQL changes | 100% (R13 step 6) | Engineer |
| Applied-revision stability | Checksum of the Databricks SQL of applied revisions (0001-0008) unchanged | pass/fail | `tests/test_dialect_migrations.py` | always pass; a change is a defect (ADR-021 addendum) | Engineer |
| Untranslated migration statements | Revision statements that need a `per_dialect` variant for Postgres | count | `grep per_dialect` in `alembic/versions` | low and justified (today 6: gateway view x2, backfill, claims data x2, tool function) | Engineer |
| User-facing error coverage | Error responses (5xx and chat error events) carrying a catalogued notice other than `unexpected`, divided by all such responses | percent | `api_request_failed` / `chat_error_event` log lines (`error_code`) | >= 95%; each `unexpected` reference gets a rule or a fix (ADR-023) | Engineer |
| Raw error leakage | Error responses whose body contains exception text, SQL or a stack trace | count | `tests/test_api_errors.py`, UI check for "Internal Server Error" | 0 (ADR-023) | Engineer |
| Navigation link integrity | Links from before the grouped left panel (`#evals/usecases`, `#evals/datasets`, `#dashboard`) and in-app links that land on a page other than the one named | count | manual check of the redirect table in `App.tsx` and the ComingSoon links (spec-workspace-v2 A1) | 0 | Engineer |
| Pages one click away | Live pages reachable from the left panel in one click, divided by live pages | percent | `Sidebar.tsx` `GROUPS` vs routed views in `App.tsx` | 100% (A1; was 71%: Datasets and Use cases sat behind Evaluations tabs) | Product lead |
| Model upgrade lead time (planned, X-4) | Days from a model's retirement notice to every affected use case approved on a replacement (or adapted prompt) and routed through Kong | days | Upgrade readiness tab: notice date in the model catalog → last release decision on the new route | Baseline: not measured (preview with sample data); target: before the provider cutoff, ≤ 14 days | Product lead |
| Pages usable without a dataset store | Workspace and Build pages that load on a local profile (open-source MLflow, no Unity Catalog), divided by those pages | percent | `tests/test_datasets_local_profile.py`; log `datasets_listing_incomplete` | 100% (X-6; Use cases and Datasets failed before); own dataset store follows in B6 | Tech lead |
| Agents reachable from the Agents page | Live agents in the Agent Registry that open from the Agents page, divided by live agents | percent | `GET /api/agents` (`runnable`) vs `agent.status = 'live'` | 100% (X-5: the Claims Copilot; left-panel entries per agent: 0) | Product lead |
| Agent registry read from the tables | Agents page loads where the registry came from the platform tables (not the built-in default) | percent | `/api/agents` `registry.source`; log `agent_registry_unavailable` | 100% on every migrated workspace; built-in only while behind 0009 | Tech lead |
| Conversations attributed to an agent | Conversations with an `agent_id` that exists in the registry, divided by all conversations | percent | `chat_session.agent_id` vs `agent.agent_id` | 100% (older conversations default to the Claims Copilot) | Tech lead |
| Left-panel items | Entries in the left panel, independent of the number of agents | count | `Sidebar.tsx` `GROUPS` | 12 in the three groups with any number of agents (was 13 with one agent, plus a conversation list, growing per agent) | Product lead |
| Agents registered from the marketplace | Agents created, edited (in place / new version) and retired on the Agent Registry Marketplace | count per org per month | `marketplace_agent_created`, `marketplace_agent_updated` (`new_version`), `marketplace_agent_retired` log lines (`lighthouse_poc.api`) | baseline after two weeks of use | Product owner |
| Agent form refusals | Saves refused, by reason: field errors (422, per field), version history (409 `version_is_history`, `version_exists`, `version_too_low`), default agent delete (409 `default_agent`) | count per week, % of saves | API responses of `POST` / `PUT` / `DELETE /api/agents/marketplace`; `api_request_refused` log lines | < 20 % of saves after onboarding; field errors trending down | Product owner |
| Agents per prompt | Prompts run by more than one agent's current version (an agent and its prompt are one to one) | count | `/api/agents/marketplace` `shared_prompts`; `platform/agent_registry.py` `shared_prompts` | 0 (the form refuses a taken prompt) | Tech lead |
| Marketplace prompt lookup time | Time for one agent's prompt read from the Prompt Registry, and lookups cut off at the limit | ms (p95); count of `prompt_registry_slow` | `GET /api/agents/marketplace/{agent}/prompt` duration; `marketplace_prompt_timeout` log lines | p95 < 1 s locally; 0 timeouts with MLflow up; the list itself never waits (0 Prompt Registry calls) | Tech lead |
| Agents with a published prompt | Marketplace agents whose prompt has a published (`@champion`) version, divided by agents | percent | the page's *Prompts published* stat (distinct prompts) | 100 % of live agents | Product owner |
| Affected use cases found (planned, X-4) | Use cases bound to a retiring model that the impact view lists, divided by those actually routed to it | percent | Upgrade readiness impact table vs gateway routes and published prompts | Target 100% | Tech lead |
| Review queue age | Age of the oldest prompt version waiting for review (Review & publish page, oldest first) | days | `GET /api/review/queue` (`pending[0].created_ms`) | < 5 working days | Product lead |
| Decisions without evidence | Versions in the review queue with no evaluation run (shown as "No evaluation yet") | count | `GET /api/review/queue` (`evidence` null) | 0 before a review meeting | Engineer |
| Clicks from Home to a decision | Clicks from opening the app to the review page of the oldest version waiting for review | clicks | manual check (Home → Waiting for review row) | <= 2 (A4: 1) | Product lead |
| Unrouted defaults | Live default app or judge models with no route in the environment's profile (Agents page warning, `default_model_routed`) | count | `GET /api/agents`, `GET /api/platform/models` | 0 (local stack today: 1, `alt-qwen-next`) | Engineer |
| Trace list latency | Time to list the latest 100 traces for Observability → Traces (cached 60 s) | ms | `recent_traces_loaded` log line (`latency_ms`) | p95 < 3000 | Engineer |
| Blank-page crashes | Pages that fail while drawing (caught by `PageBoundary`, shown as the "This page could not be shown" notice) | count | browser console `page_render_failed`; manual tab round trips (Overview ↔ Model drill-down ↔ Traces) | 0 (fixed 2026-12-01: Overview drew drill-down data while the new request ran) | Engineer |
| Manual fixes during setup | Edits needed outside `config/workspace.yaml` to set up a workspace (doctor code-scan hits plus hand edits) | count | doctor report (`doctor_completed`, code scan section) | 0 | Engineer |
| Doctor MISSING count | Findings with status MISSING in one doctor run | count | `doctor_completed` log line (`kpi_name=doctor_missing_count`) | 0 before the first deploy | Engineer |
| Setup time to first answer | Minutes from unzip to the copilot answering on a fresh workspace | minutes | manual stopwatch in the setup log | < 60 | Product owner |
| Features switched on vs shipped scope | Features reported `true` in `/api/health` that are not in the demo scope (registry, review, evals, datasets, usecases, playground, scorers, observability, lakebase, home) | count | `GET /api/health` (or `/api/bootstrap`) `features` | 0 for the client demo | Engineer |
| Feature-off notices served | Requests answered with `feature_disabled` (a link or client calling a switched-off route) | count | HTTP 404 responses whose body code is `feature_disabled` (middleware in `api/app.py`) | 0 from the UI (links are hidden) | Engineer |
| Direct model call success | Share of model calls through `databricks_serving` that end `ok` | percent | `model_invocation.status` | >= 99% | Engineer |
| Lakebase connected | `/api/health/deep.lakebase.connected` is true on the demo app | boolean | `GET /api/health/deep` (signed in), Observability → Lakebase | true before every demo | Engineer |
| Config fields unresolved before deploy | MISSING findings of the doctor for fields in `docs/required-config.md` | count | doctor report | 0 | Engineer |
| Role matrix agreement | Cells of the spec's role matrix that the shipped role catalog decides as specified | percent | `tests/test_access_core.py::test_role_matrix` (CI) | 100% | Product owner |
| Access would-deny rate | Checks denied in `access.mode: audit` divided by all checks, before switching to `enforce` | percent | `access_decision` log lines (`access_outcome=would_deny`) | explained, then 0 for demo flows | Engineer |
| Self-approvals refused | Approve or publish attempts refused by separation of duties (organizations with `self_approval = blocked`, ADR-029) | count | `access_decision` log lines (`access_rule=separation_of_duties`) | tracked; self-approvals recorded = 0 in blocked organizations | Product owner |
| Self-approvals recorded | Approvals where the author approved their own version (organizations with `self_approval = allowed`, AC13) | count per org per week | version tag `lighthouse_approval_self_approved = true`; `release_decision` rows with `author_principal_id = reviewer_principal_id` | reported, no target; 0 in blocked organizations | Product owner |
| Time to decision | Hours from a version's registration to its approval or rejection, per organization ("Waiting for your review" on Home, AC13) | hours (median) | review queue `created_ms` → `lighthouse_approval_decided_at` | baseline after two weeks of use; target: shorter than before AC13 | Product owner |
| Rows without an organization | Rows of the org-scoped tables (use_case, agent, agent_version, release_decision, eval_dataset_change, eval_run, model_invocation, gateway_usage) with `org_id` NULL after revision 0010 | count | `SELECT count(*) ... WHERE org_id IS NULL` per table (`tests/test_postgres_platform.py` proves the backfill) | 0 after the migration; NULL only for rows written before AC5 | Engineer |
| Access audit write failures | Audit rows that could not be written | count | `access_audit_write_failed` log lines (`lighthouse_poc.access.store`) | 0 | Platform owner |
| Sign-in refusals | Sign-ins refused (disabled account, no organization) or identities rejected (bad or expired token) | count per day, by reason | `access_audit` rows `action = 'sign_in'`, `outcome = 'deny'`; `api_request_refused` log lines with `error_code` `identity_rejected` | baseline: measure in AC12; target: rejected identities 0 outside attacks | Platform owner |
| Active sessions | Unrevoked, unexpired `auth_session` rows | count | `auth_session` (`revoked_at IS NULL AND expires_at > now`) | baseline: measure in AC12 | Platform owner |
| Calls without an organization | Model calls whose `model_invocation.org_id` is empty (recorded after AC9) | % of calls per day | `model_invocation` (`org_id IS NULL AND event_time >= <AC9 release>`) | 0 % | Platform owner |
| Cost per organization | Model cost charged to each organization per month | USD per org per month | `org_chargeback` query (overview `chargeback`) | baseline: first month after AC9 | Platform owner + org admins |
| Conversations without an owner | Conversations created after AC10 with no `principal_id` (sign-in missing on the chat path) | count per day | `chat_session` (`principal_id IS NULL AND created_at >= <AC10 release>`) | 0 with access on | Platform owner |
| Error details opened | Notices whose details an administrator opened, and the share still kept when opened (not expired or on another instance) | count, % | `access_audit` (`error.details.view`), `/api/errors` 404s | ≥ 90% found when opened within a day | Platform team |
| Access changes from the UI | Grants, revocations and group-mapping changes made on *Access & roles*, and the share refused (self-change, last admin, role not held) | count, % | `access_audit` (`action` grant / revoke / mapping.*) | every change audited; refusals < 10% | Org admins |
| Sign-in page reach | Share of browser sessions that reach a page after *Sign in to Lighthouse* without an error notice | % | `/auth/*` responses, `sign_in_refused` notices | ≥ 98% | Platform team |
| Service principals | Active service principals per organization, and those unused for 90 days | count | `principal` (`kind = 'service'`), `last_sign_in_at` | every one owned and used; 0 unused > 90 days | Org admins |
| Self-approval attempts | Approve or publish requests refused (or would be, in audit) because the principal authored the version | count per week | `access_audit` rows with `reason` `separation_of_duties`; CLI `promote` refusals | 0 in enforce after onboarding | Platform owner |
| Access denials | Requests refused by the route guard (or that would be, in audit) | count per day, by permission and rule | `access_audit` rows with `outcome` `deny` / `would_deny`; `api_request_refused` log lines | baseline: measure in audit before enforce; target: no would-deny for the personas' intended flows | Platform owner |
| Prompts shared | Shares given, and the share of them outside the organization (ADR-043) | count per month, % | `access_audit` rows with `action = 'prompt.share'`; `resource_share` (`outside`); `prompt_shared` log lines | baseline after a month of use | Org admins |
| Prompts cloned | Copies made of a prompt | count per month | `prompt_cloned` log lines (`kpi_name` `prompts_cloned`); failures: `prompt_clone_incomplete` | baseline after a month of use; 0 incomplete | Product owner |
| Prompts without an owner | Prompts no person owns: only administrators and reviewers see them | count | `lighthouse platform prompts assign-owner` (its summary); *No owner* in the Prompt Registry | 0 | Org admins |
| Undeclared routes | Routes without an entry in `api/permissions.py` | count | `test_every_route_declares_a_permission`; `route_without_permission` log lines | 0 | Platform owner |
| SSO callback failures | `/auth/callback` sign-ins that ended in a notice (state, nonce, token or IdP error) | count per day, by `error_code` | `sign_in_failed` log lines (`lighthouse_poc.api.auth`) | baseline: measure in AC12; target: < 1 % of sign-ins | Platform owner |
| Sign-in latency | Time from identity to session (principal lookup, group sync, session write) | ms, p95 | `/auth/dev/login`, `/auth/callback` request duration | < 300 ms on RDS for PostgreSQL / local Postgres | Platform owner |
| Local setup readiness | Checks of `python3 scripts/setup_local.py --check` that pass (containers, MLflow, Kong, schema at head, sign-in data, UI build; Keycloak and Ollama models are warnings) | passed / required checks | the script's summary line (`Ready` / `Not ready: N check(s) failed`) on a developer laptop | 100 % after a pull + one setup run | Lead |
| Local setup time after a pull | Wall time of `python3 scripts/setup_local.py` on a laptop whose stack is already installed | seconds | `time python3 scripts/setup_local.py` | baseline 19 s (Lead's laptop, 2026-12-15, no package reinstall); target < 60 s | Lead |
| Pull requests ready on first review | Pull requests into `dev` whose description carries the all-✅ summary of `python3 scripts/check_before_pr.py` and whose first CI `test` run passes | % of pull requests | pull request description and the first `test` run (GitHub) | 100 %; baseline: #149 (UM1) passed CI but broke 2 Postgres tests that CI did not run | Lead |
| Must-fix findings found before the Lead | Must-fix findings raised by a teammate's `/review-pr` divided by all must-fix findings (teammate's + the Lead's at merge) | % | pull request reviews (GitHub) | ≥ 90 %; baseline: #149, 1 of 1 found by the Lead | Lead |
| Copilot kit in step | Pull requests that change our agent rules or skills and change the Copilot kit too (or carry `no-kit-change`) | % | `pr-ready` (`scripts/kit_sync_check.py`) | 100 % | Lead |
| App started on a schema behind head | App starts that logged `platform_schema_behind` (local Postgres profiles) | count | `platform_schema_behind` log lines (`lighthouse_poc.api.app`) | target 0 (the setup command upgrades first) | Lead |
| Evaluations in their use case's experiment | Evaluation runs logged to `<experiment>-<use case>` instead of the shared experiment (US2) | % of runs per week | `eval_run.experiment_id` against the use case's experiment; `use_case_experiment_fallback` log lines | 100 % locally; 0 fallbacks | Product owner |
| Experiments not assigned | Experiments made outside the platform that belong to no organization as a use case (US2) | count | *Use cases → All experiments*; `use_case` rows with `managed` true | baseline: 7 locally (2026-12-15); no target, leaving one unassigned is allowed | Org admins |
| Experiment assignments | Experiments labelled, assigned or unassigned | count per month | `access_audit` rows with `action = 'usecase.experiment.assign'` and `target_type = 'experiment'` | every change audited | Org admins |
| Scorer versions saved | Versions saved per use case, and the share drafted by the studio (US3) | count per month, % | `scorer_version` (`created_at`, `ai_drafted`); `scorer_version_saved` log lines | baseline after US4 | Product owner |
| Scorer files damaged or missing | Reads refused because the file is gone or its SHA-256 differs | count | `scorer_file_damaged` notices (`api_request_refused`, `error_code`), from US4 on | 0 | Platform owner |
| Unused scorer files | Files written whose row could not be recorded | count | `scorer_version_not_recorded` log lines | 0 | Platform owner |
| Scorer check pass rate | Checks where the scorer judged all of its own examples correctly (US4) | %, per kind | `scorer_version.check_status`; `scorer_checked` log lines | baseline after two weeks of use | Product owner |
| Scorer time to approval | Hours from saving a version to its approval or rejection | hours (median) | `scorer_version.created_at` → `decided_at` | baseline after two weeks of use | Org admins |
| Self-approved scorers | Approved versions whose author approved them | % per org | `scorer_version.self_approved` | reported, no target | Org admins |
| Runs from a configuration | Evaluation runs that followed a saved configuration (US5) | % of runs per use case | `eval_run.config_id` not NULL | baseline after two weeks of use | Product owner |
| Configurations stopped as outdated | Runs refused because something pinned had changed | count per month | notices `eval_config_outdated` in the server log | reported, no target | Org admins |
| Use cases created in the app | Use cases with their own experiment made from *Create use case* (Use cases page, or the link in the *Create prompt* dialog) | count per org per month | `use_case` rows (`managed`, `gate_settings` not NULL) | baseline after US5 | Product owner |
| App use cases with their own prompt | Use cases made in the app that have a prompt of their name (X-16) | % | *Use cases*; `prompt_created_from_app` log lines against `use_case` rows (`managed`) | baseline after two weeks of use | Product owner |
| Studio drafts usable at once | Scorer drafts valid without a repair (US7) | % of drafts | `studio_scorer_drafted` log lines (`kpi_name` `studio_draft_attempts` = 1) | baseline from first use | Product owner |
| Studio drafts given up | Drafts still wrong after two repairs | % of drafts | `studio_scorer_drafted` log lines, `status` `invalid` | below 5 % | Product owner |
| Studio records drafted | Golden records the studio offered, of those asked for (US8) | records per request, by scenario | `studio_records_drafted` log lines (`kpi_value`, `scenario`, `attempts`) | baseline from first use | Product owner |
| Old product name in the UI | Visible texts of the web UI that still say Lighthouse (X-31) | count | `tests/test_brand_rules.py` | 0 | Lead |
| Accessibility findings | Findings of `npm run a11y`: axe-core (WCAG 2.1 A and AA, best practice) on 21 pages in both themes, width at 320 px, keyboard basics (X-30) | count | `web/scripts/a11y.mjs` on the local app | 0 | Lead |
| Places below the required contrast | Findings `color-contrast` of axe-core over 18 pages and sign-in, light and dark (X-29) | count | a browser check with axe-core; token pairs in `tests/test_brand_rules.py` | 113 before, 0 expected | Lead |
| Failing models | Models with at least 3 failed calls that make up 10 % or more of their calls in 7 days (X-32) | count per org | *Platform pulse* on Home (`GET /api/dashboard`) | 0 | Platform owner |
| Versions waiting too long | Versions not older than the published one that wait more than 7 days for a decision (X-32) | count per org | card *Waiting over 7 days* on Home (`GET /api/review/queue`) | 0 | Product owner |
| Scorers with a low pass rate | Scorers below 80 % (hard gates below 100 %) in the latest run that used them (X-27) | count per org | card *Low pass rate* on Scorers (`eval_case_result`, `eval_run`) | looked at before an approval | Product owner |
| Correct answers a scorer accepts | Share of the dataset's expected answers a scorer passes when it is tried on them (X-26); below 100 % the scorer or the records are wrong | accepted records, next to the records tried | `scorer_checked` log lines with `kpi_name` `scorer_trial_accepted` (`kpi_value`) | all of them before approval | Product owner |
| Studio records kept | Records in the current golden sets that the studio drafted | % of records | dataset records with the tag `drafted_by: studio` | baseline from first use | Product owner |
| Studio drafts approved | AI-drafted scorer versions that a person approved | % of AI-drafted versions | `scorer_version.ai_drafted` and `status` | baseline from first use | Org admins |
| Dataset versions saved | Versions saved from the app per use case (US6) | count per month | `eval_dataset_change`; `eval_dataset_saved` log lines | baseline after two weeks of use | Product owner |
| Uploaded records kept | Records picked of those uploaded, from the default note "x of y uploaded records picked" | % per upload | `eval_dataset_change.change_note` (v1 and uploads without an own note) | reported, no target | Product owner |
| Dataset templates downloaded | Templates downloaded from *Upload sample*, by format | count per month | `dataset_template_downloaded` log lines (`kpi_name` `dataset_templates_downloaded`, `use_case`, `format`) | baseline after a month of use | Product owner |
| Dataset copies missing in MLflow | Saves whose MLflow copy was skipped | % of saves | `eval_dataset_saved` log lines, `status` not `written` | 0 % where the use case has an experiment | Platform owner |
| Interrupted dataset saves | Versions whose records are not all stored | count | `eval_dataset_change.record_count` against `eval_dataset_snapshot` rows | 0 | Platform owner |
| Page introduction length | Words shown under a page's title before its content; background belongs behind the ⓘ button (X-24) | words per page | `subtitle` of `Page` in `apps/lighthouse_demo/web/src/components` | before X-24: up to 35; target at most 10 | Product owner |
| Prompts per use case | Evaluation specs that share a use case (X-25) | specs per use case | `use_case:` in `config/evals/*.yaml` | `use_case_studio`: 2; others 1; reported, no target | Product owner |
| Use cases complete in MLflow | Steps reported `done` by `lighthouse platform experiments sync` | % of steps | its output; `experiment_asset` log lines | 100 % locally; on a workspace each `skipped` has a reason | Platform owner |
| Gateway sync delay | Time to write one saved agent to the AI gateway (AG2) | seconds | `gateway_agent_written` log lines with `kpi_name` `gateway_sync_delay` | under 1 s locally; the gateway's nodes follow within seconds | Platform owner |
| Gateway differences repaired | Agents added, corrected or removed by the regular check because the gateway differed from the registry (AG2) | count per day | `gateway_check_repaired` log lines with `kpi_name` `gateway_differences_repaired` | 0 after the first check | Platform owner |
| Gateway log delay | Time from a call to its row in `gateway_usage` (B3) | seconds | `gateway_usage_synced` log lines with `kpi_name` `gateway_log_delay`; `synced_at` minus `event_time` | under 60 s; measured locally 3 s | Platform owner |
| Calls without a prompt version | Calls of registered agents whose log line names no prompt version, divided by their calls (B3, AG3) | percent | `gateway_usage` rows with `agent_id` and empty `prompt_version` | under 5 % once agents send the header | Agent owner |
| Alias changes without a new evaluation | Aliases moved to another model whose published prompts have no evaluation run after the change (AG4) | count | `gateway_model.changed_at` against `eval_run.finished_at` per model | 0 | Platform owner |
| Stop delay | Time from an administrator's stop to the last answered call of the agent (AG7) | seconds | `gateway_agent_stopped` log time against the newest `gateway_usage` row of the agent with status 200 | under 30 s | Platform owner |
| Statements per request | SQL statements the app runs for one request of a route (PF0, PD-1) | count per request | `Server-Timing` header (`sql;desc`) and the `request_timing` log line (`sql_statements`); `scripts/perf_probe.py` | local baseline in the Progress log of PF0 (17 on `/api/prompts`, 5 on `/api/evals/jobs`); after PF1 (ADR-046) 3 and 1, in its Progress log; PD-4 sets the targets | Platform owner |
| Route latency | p50 and p95 of a route, cold and warm, as a person meets it (PF0, PD-4); time until the response starts, so an open stream does not count its lifetime | milliseconds | `scripts/perf_probe.py` (client side), and `ttfb_ms` of the `request_timing` line or `total` in `Server-Timing` (server side; `total_ms` is until the response ends and is not used for latency) | warm core routes p95 at most 1 s on the client's workspace (PD-4) | Platform owner |
| SQL share of a request | `sql_ms` divided by `ttfb_ms` of a route (PF0) | percent | `request_timing` log line | reported; PF1 to PF3 lower it | Platform owner |
| Query cache hit rate | Cached warehouse reads answered from the cache divided by all of them (PF3) | percent | `query_cache` in `GET /api/cache` (`hits`, `misses`) and `cache_hits`, `cache_misses` of the `request_timing` line | warm pages stay warm through signed-in use (a hit rate that does not fall with the number of requests); PF9 sets the number | Platform owner |
| Query cache evictions by reason | Cached reads dropped, by why (`write:<domain>`, `write:unknown`, `expired`, `job_done:<domain>`) (PF3) | count | `query_cache.evictions` in `GET /api/cache`; `cache_evict_reasons` of the `request_timing` line | none for `write:access`; `write:unknown` close to 0 (a table to list in `api/query_cache.py`) | Platform owner |
| Session writes | `UPDATE`s of a session's last-seen time (PF3) | count per session per minute | Postgres `pg_stat_user_tables` for `auth_session`, or the access statements of `request_timing` | at most 1 per session per minute, however many requests | Platform owner |
| Gateway connection saves | Connections to the AI gateway saved in the app (X-41) | count per month | `gateway_connection_saved` log lines (`kpi_name` `gateway_connection_saves`) and the access audit | trend; no target | Platform owner |
| Organization renames refused | Renames refused as taken, invalid or the default organization (UM1) | count per month | `org_rename_refused` log line (`reason`: OrgNameTaken, OrgNameInvalid, DefaultOrgLocked) and the access audit | explained, near 0 | Platform owner |
| People added before first sign-in | People added as `invited` divided by people added (UM2) | percent | access audit `person.add` (`reason`: invited, roles_added, unchanged) | over 80 % after go-live | Platform owner |
| Cross-org additions refused | Adds, edits and group mappings refused because the person belongs to another organization (UM2; file rows in UM3) | count per month | access audit `reason` `person_in_other_org` and `other_org`; `person_in_other_org` log line | explained | Platform owner |
| Time to onboard a person | Minutes from *Add person* to the person's first sign-in with the right role (UM2) | minutes, median | access audit `person.add` (invited) to `person.link` of the same principal | under 1 day (people), under 10 min (admin work) | Platform owner |
| People onboarded by file | People added through a file divided by people added (UM3) | percent | access audit `person.import` (one event per file, counts in `reason`) against `person.add` | reported, no target | Platform owner |
| Files refused | Uploaded people files refused whole (size, encoding, columns, formula cell) or by the hourly limit (UM3) | count per month | access audit `person.import` with outcome `deny` (`reason`: too_large, not_utf8, header, formula, …); `people_file_refused` log line | explained | Platform owner |
| People moved | Moves of a person to another organization by a superadmin, and moves refused by rule (UM4, UM-D12) | count per month | access audit `person.move` at platform scope (superadmins and auditors): outcome `allow` (`reason`: from_org, to_org, roles, owned, shares, reason_length), `deny` with the rule (self_change, person_invited, person_suspended, same_org, org_suspended, last_admin, reason_short, owner_required, owner_invalid, person_changed, undone); `person_moved` / `person_move_failed` log lines | reported, no target; `undone` and `undo_incomplete` explained | Platform owner |
| Platform-person changes refused | Edits, suspensions, reactivations and removals of a person holding a platform role refused because the caller is not a superadmin (UM-D6). Since X-58 the *People* page shows these actions disabled with the reason, so each refusal means a caller went around the page | count per month | access audit `outcome` `deny` with `reason` `platform_person` (`person.edit`, `person.suspend`, `person.reactivate`, `person.remove`); `person_change_refused` log line | 0 after X-58 | Platform owner |

For each module, feature or bug fix, record KPI change, baseline, target and measurement source in its PR/commit notes. Avoid logging raw narratives, diagnoses, death details, personal identifiers or secrets.

### Superadmin override (X-56, ADR-045)

| KPI | Definition | Unit | Collection point | Baseline / target | Owner |
|---|---|---|---|---|---|
| Override decisions | Access decisions allowed by rule `override` (superadmin), per day | count | access audit (`rule = override`) | baseline: first week on a workspace; review if a production organization shows many | Lead |
| Superadmins | People with an effective `superadmin` binding | count | `role_binding` | target: 1-3 per workspace | Lead |
| Ledger read at session start | Bytes an assistant or developer reads to start a session: `board.md` + `state.md` + the three newest log entries (X-60) | KB | `python3 scripts/ledger.py status` and the files it names | baseline 150 KB (the single `docs/ledger.md`, 2026-12-20); target under 20 KB | Lead |
| Plan fits the board | Findings of `plan-check` on a spec when its planning pull request is marked ready (X-101) | count | `python3 scripts/ledger.py plan-check docs/spec-<topic>.md` | baseline: 2 on the first plan checked (MM); target 0 | Lead |
| P0 age | Days a `P0` row of the Work board stays open, from the day it got P0 to `done` (X-61) | days, median and longest | `docs/ledger/board.md` *Updated* and the archive | under 3 days | Lead |

### Background jobs: spike baselines (Q0, ADR-048)

Measured with `scripts/spike_pgqueuer.py all` (PgQueuer 2.3.1, local Postgres 16, 2026-12-21). They are the baselines for the
*Queue wait*, *Worker throughput* and *Jobs lost* KPIs of `docs/spec-async-jobs.md`; Q3 and Q14 measure the real worker against them.

| KPI | Definition | Unit | Collection point | Baseline / target | Owner |
|---|---|---|---|---|---|
| Wake-up latency | Enqueue to start of one job on an idle worker | ms, p50/p95 | spike `wakeup` (later `job` timestamps) | baseline local 59/93 ms with NOTIFY; with NOTIFY lost it follows the poll interval (9.0/9.6 s at a 10 s `dequeue_timeout`); target p95 under 1 s with NOTIFY, under the poll interval without | Lead |
| Worker throughput | Jobs finished per second for 300 jobs of 50 ms, 4 at a time per worker | jobs/s | spike `throughput` | baseline local 24.7 (1 worker), 76.5 (3 workers): 3.1 times; target: rises with workers | Lead |
| Jobs run twice | Jobs started by two workers while both were alive | count | spike `throughput` (`jobs_run_twice`) | baseline 0 of 600; target 0 | Lead |
| Re-run after a lost worker | Time from a worker's SIGKILL to another worker starting its job | s | spike `heartbeat` | baseline 6.0 s at `heartbeat_timeout` 6 s (= the timeout); target: the configured timeout | Lead |
| Wake-up latency on Lakebase | As *Wake-up latency*, Lakebase (Free Edition) from a laptop about 270 ms away | ms, p50/p95 | spike `wakeup` with `--label lakebase-…` | baseline 775/1142 ms (direct host); NOTIFY not delivered through the pooled host; Q3 measures a worker in the same region | Lead |
| Worker throughput on Lakebase | As *Worker throughput*, same Lakebase run | jobs/s | spike `throughput` | baseline 1.7 (1 worker), 4.9 (3 workers), bound by the round trip; Q3 measures in region | Lead |

### Operational store (Q1, ADR-048)

| KPI | Definition | Unit | Collection point | Baseline / target | Owner |
|---|---|---|---|---|---|
| Operational store migrations applied | Completed runs of our `ops_*` revisions (upgrade or downgrade) | count per run | log event `ops_migration_completed` (`kpi_name` `ops_migrations_applied`) | target: every deploy runs one (idempotent); 0 `ops_migration_failed` | Lead |
| Operational store status | Result of the capability check | OK / SKIPPED / BEHIND / UNREACHABLE | `lighthouse platform ops status`, setup readiness, notebook 02 | baseline local `OK` (ops_0001, queue tables present); Databricks `SKIPPED` until the worker is wired (Q3); target `OK` wherever a store is configured, never `BEHIND` after a deploy | Lead |
| Operational store upgrade time | Wall time of `lighthouse platform ops upgrade` (our revisions and `pgq upgrade`) | s | CLI run | baseline local 1.6 s when already at head, CLI start included; target under 30 s on Lakebase | Lead |

### Background jobs: core module (Q2, spec-async-jobs QD-3 to QD-6)

| KPI | Definition | Unit | Collection point | Baseline / target | Owner |
|---|---|---|---|---|---|
| Jobs queued | Jobs written with their queue entry, per kind | count per day | log event `job queued` (`kpi_name` `jobs_queued`, `job_kind`) | baseline 0 (no kind registered until Q6-Q11); target: every long action of the app goes through it after Q11 | Lead |
| Dedupe hits | Requests answered with the first job instead of a new one | % of enqueue calls | `jobs_deduplicated` / (`jobs_queued` + `jobs_deduplicated`) | measured from Q6; a double click never makes two jobs (tests: 4 simultaneous requests, 1 job and 1 queue entry) | Lead |
| Enqueue atomicity | Jobs without a queue entry, or queue entries without a job | count | `tests/test_postgres_jobs.py`; later a doctor check (Q10) | target 0 | Lead |
| Waiting-limit refusals | Enqueues refused because the person has `jobs.queued_per_person` jobs of the kind waiting | count per day | log event `job waiting limit` (`kpi_name` `jobs_waiting_limit`) | target: rare (< 1 % of enqueues); a rising count means the limit or the workers need raising | Lead |
| Refused on re-check | Queued jobs failed with `job_access_changed` before they started (suspended, role removed, organization changed) | count per day | log event `job refused on recheck` (`kpi_name` `jobs_refused_on_recheck`) | target: only after real access changes; never for a person who still has the permission | Lead |
| Cancellations | Jobs cancelled while queued or asked to stop while running | count per day | log event `job cancel` (`kpi_name` `jobs_cancelled`) | baseline from Q5 (cancel in the UI) | Lead |

### Background jobs: worker (Q3, spec-async-jobs QD-5, QD-8, ADR-048)

| KPI | Definition | Unit | Collection point | Baseline / target | Owner |
|---|---|---|---|---|---|
| Jobs finished by status | Jobs that ended in a worker, by kind and status (succeeded, failed, cancelled, retried) | count | `/metrics` `lighthouse_worker_jobs_finished_total`; log events `job succeeded` / `job failed` / `job cancelled` | target: failed < 2 % of finished once kinds run (Q6-Q11) | Lead |
| Job duration | Time from a job's start to its end in the worker | seconds (sum and count per kind) | `/metrics` `lighthouse_worker_job_seconds` | baseline per kind from Q6; the Activity page shows it (Q5) | Lead |
| Jobs running | Jobs running in one worker now | gauge | `/metrics` `lighthouse_worker_jobs_running`; `/health` `running` | at most `worker.max_concurrent`; AWS scales the service on the queue depth (Q14) | Lead |
| Fair-use holds | Jobs offered again because the person or organization had its running limit | count | `/metrics` `lighthouse_worker_jobs_held_total` | target: only under load; a steady rise means the limits or the workers need raising | Lead |
| Re-run after a lost worker | Time until a killed worker's job runs again, and whether its result stays correct | seconds; yes/no | `tests/test_postgres_worker.py` (SIGKILL mid-job) | measured locally: re-run after the 2 s heartbeat timeout, one record left; target: within `worker.heartbeat_timeout` + `dequeue_timeout` (35 s at the defaults) | Lead |
| Timeouts | Jobs stopped for running longer than their kind's `timeout_seconds` | count per day | log event `job timed out`; `job.notice_code` `job_timed_out` | target: rare; a steady count means the kind's timeout or its batch size needs changing | Lead |
| Interrupted jobs | Jobs failed because their worker was lost again after one restart | count per day | log event `job interrupted too often` (`kpi_name` `jobs_interrupted`) | target 0; each one is looked at (it may be what stops the worker) | Lead |
| Fair-use races | Times two workers ran more of one person's jobs than `per_person` allows | count | `tests/test_postgres_worker.py` (2 workers, `per_person` 1, 6 jobs) | 0 (fails 3 of 3 runs without the lock) | Lead |
| Duplicate runs | Jobs run by two workers at the same time | count | `tests/test_postgres_worker.py` (2 workers, 20 jobs) | 0 (measured: 20 jobs, each run once, both workers took work) | Lead |
| Idle stop | Whether the embedded worker stops polling after `worker.idle_stop` quiet seconds and restarts on the next enqueue | yes/no; polls per idle hour | `tests/test_worker.py`; `/metrics` `lighthouse_worker_polling` | yes; 0 polls while stopped, so Lakebase can scale to zero | Lead |

### Background jobs: API and live updates (Q4, spec-async-jobs QD-5, QD-7)

| KPI | Definition | Unit | Collection point | Baseline / target | Owner |
|---|---|---|---|---|---|
| Change-to-screen latency | Time from a job's change to its event on the person's stream | seconds | `tests/test_job_routes.py` (same process), `tests/test_postgres_jobs.py` (another process, NOTIFY) | locally < 1 s in both tests; target < 1 s with NOTIFY, at most the polling interval (2 s, backing off to 15 s while quiet) without | Lead |
| Streams without NOTIFY | Streams closed while the process was not listening (they relied on polling) | % of `jobs_stream_closed` with `listening` false | log event `job stream closed` (`kpi_name` `jobs_stream_closed`, `listening`, `mode`) | baseline from the first Lakebase run (its pooler may drop NOTIFY); target 0 % on Amazon RDS | Lead |
| Open streams | Streams opened per day, per organization | count per day | log event `job stream opened` (`kpi_name` `jobs_stream_opened`) | baseline from Q5 (the Activity tray opens one per signed-in tab); each closes after at most 5 minutes and the browser reopens it | Lead |
| Streams ended by an access change | Live streams closed because the person may no longer see jobs (suspended, role removed, organization changed), checked on every cycle | count per day | log event `job stream access changed` (`kpi_name` `jobs_stream_access_changed`) | target: only after an access change; each one ends within one cycle (at most 15 s) | Lead |
| Cross-organization reads | Job detail, cancel or impact answered with anything but `job_not_found` for another organization's job | count | `tests/test_job_routes.py` | target 0 | Lead |

### Activity in the UI (Q5, spec-async-jobs)

| KPI | Definition | Unit | Collection point | Baseline / target | Owner |
|---|---|---|---|---|---|
| Notice delay | From a job's end to the person's finish notice (toast and screen-reader message) | s | browser: the job's `finished_at` against the toast; locally a job finished by another process was announced within the 3 s wait of the check | target under 2 s with the stream (spec); at most the polling interval (3 s) without it | Lead |
| Polls while live | `/api/jobs` calls while the stream is live | count per signed-in tab | browser network log; `src/lib/activity.test.ts` (live) | target 0 after the one list at start (locally: one list and one stream for a page load) | Lead |
| Evaluation list readers | Pollers of `/api/evals/jobs` per tab | count | `tests/test_activity_ui.py` | 0 since Q6 (the route is gone; evaluations come with the job feed); before: baseline 1 (the evaluation-only provider); target 1 (the Activity provider), 0 once Q6 moves evaluations onto the queue | Lead |
| Doctor run response | Time for `POST /api/platform/doctor/run` to answer | ms | `tests/test_api_doctor.py` (`202`); browser | baseline: the whole doctor run (seconds to a minute on a workspace); target under 1 s (QD-1) | Lead |
| Finished jobs without a notice | Jobs started in a tab that ended without a toast or announcement there | count | `src/lib/activity.test.ts` (quick jobs, crossing states) | target 0 | Lead |

### Evaluations on the queue (Q6, spec-async-jobs)

| KPI | Definition | Unit | Collection point | Baseline / target | Owner |
|---|---|---|---|---|---|
| Evaluation start response | Time for `POST /api/evals/jobs` to answer | ms | `request_timing` (PF0); `tests/test_api_registry.py` (`202`) | before: a job in the API's own memory; target under 1 s (QD-1) with the job written to the store | Lead |
| Evaluations surviving a restart | `eval.run` jobs that finish after the API restarted while they waited or ran (a worker service) | % | `job` rows (`ops_store` postgres/lakebase) | before: 0 % (the queue was in the API's memory); target 100 % with a worker service; an embedded worker resumes waiting ones | Lead |
| Evaluation wait | Time an `eval.run` job waits before it starts (fair use: one per person, two per organization) | s, p50/p95 | `job.started_at - job.queued_at` | baseline from the first team rehearsal; target p95 under 5 minutes | Lead |
| Evaluations without a verdict | `eval.run` jobs that failed with `eval_no_verdict` | % of finished | `job.notice_code`; log event `eval_job_no_verdict` (`exit_code`, `cli_error`) | target under 5 %; each one read in the worker log | Lead |
| Trace page waits | Results pages that waited on a trace search in the request | count | the route (`/api/evals/runs/{id}/traces` never searches; `tests/test_api_registry.py`) | before: every first open (up to 120 s); target 0 | Lead |
| Trace loads failed | `eval.traces` jobs that failed after their retry (`eval_traces_unavailable`) | count per day | `job.notice_code`; log event `eval_traces_unavailable` (`error_type`) | target 0 on a workspace with trace access; each one shown on the results page with *Load again* | Lead |
| Partial trace loads | `eval.traces` results with fewer traces than the run's cases (or unreadable ones) | % of loads | log event `eval_traces_loaded` (`complete`, `expected`, `unreadable`); every load counts the run's cases, also a review decision's reload | target under 5 %; read again after ten minutes | Lead |
| Trace results cleared | `eval.traces` results dropped after 30 days | count per day | log event `job results cleared` (`kpi_name` `job_results_cleared`) | target: every result older than 30 days, within an hour | Lead |

### Playground on the queue (Q7, spec-async-jobs)

| KPI | Definition | Unit | Collection point | Baseline / target | Owner |
|---|---|---|---|---|---|
| Playground start response | Time for `POST /api/playground` and `/api/playground/run` to answer | ms | `request_timing` (PF0); live check 2026-12-22: 30 ms | before: the whole model call (seconds); target under 1 s (QD-1) | Lead |
| Playground runs at once | Most `playground.run` jobs running at the same time in one process | count | `tests/test_playground_jobs.py` (6 runs, `max_concurrent` 8: at least 4 at once); `/metrics` `lighthouse_worker_jobs_running` | before: 1 (one lock for every Playground call and chat turn); target `worker.max_concurrent` per worker | Lead |
| Playground attribution | Playground calls tagged with another run's tracker (or a chat turn's) | count | `tests/test_playground_jobs.py` (one tracker per run, none process-wide) | 0 | Lead |
| Playground wait | Time a `playground.run` job waits before it starts | s, p50/p95 | `job.started_at - job.queued_at` | target p95 under 2 s while fair use allows; a rising wait means raising `jobs.kinds.playground.run` or `worker.max_concurrent` | Lead |
| Playground runs reopened | Runs opened again from *History* or a finish notice | count per day | `GET /api/playground/history/{id}` in `request_timing` | baseline from the first team rehearsal | Lead |
| Playground results cleared | `playground.run` results dropped after 30 days | count per day | log event `job results cleared` (`kpi_name` `job_results_cleared`) | target: every result older than 30 days, within an hour | Lead |

### Studio and scorer checks on the queue (Q8, spec-async-jobs)

| KPI | Definition | Unit | Collection point | Baseline / target | Owner |
|---|---|---|---|---|---|
| Studio start response | Time for `POST .../studio/scorers`, `.../studio/records`, `.../scorers/trial` and `.../versions/{v}/check` to answer | ms | `request_timing` (PF0) | before: the whole draft (tens of seconds on a local model); target under 1 s (QD-1) | Lead |
| Studio drafts at once | Studio and scorer jobs running at the same time in one process | count | `/metrics` `lighthouse_worker_jobs_running` | before: 1 (drafts took the process-wide lock); target `worker.max_concurrent` per worker | Lead |
| Studio job failures | `studio.*` and `scorer.*` jobs that ended `failed`, by notice code | count per day | job store (`notice_code`) | baseline from the first team rehearsal; a rise names the model or judge route | Lead |
| Studio results cleared | Studio and scorer results dropped after 7 days | count per day | log event `job results cleared` (`kpi_name` `job_results_cleared`) | target: every result older than 7 days, within an hour | Lead |

### Datasets and imports on the queue (Q9, spec-async-jobs)

| KPI | Definition | Unit | Collection point | Baseline / target | Owner |
|---|---|---|---|---|---|
| Upload start response | Time for `POST /api/datasets`, `.../records`, `/api/datasets/preview`, `.../golden/adopt` and a people file to answer | ms | `request_timing` (PF0) | before: the whole write (seconds for hundreds of records); target under 1 s above `jobs.inline` (QD-1) | Lead |
| Uploads in the background | Requests above `jobs.inline` that became `dataset.*`, `golden.adopt` or `people.import` jobs, by kind | count per day | job store (`kind`) | baseline from the first team rehearsal; tune `jobs.inline` if most small uploads still wait | Lead |
| Import job failures | `dataset.*`, `golden.adopt`, `people.import` and `seed.import` jobs that ended `failed`, by notice code | count per day | job store (`notice_code`) | target 0 outside a store outage; each one names its cause in the notice | Lead |
| People rows audited | `person.import.row` events per people-import job against its row count | ratio | access audit (`request_id` = job ID) | target 1.0: every row's outcome readable by the admin (ADR-052) | Lead |

### Chat turns on the queue (Q11, spec-async-jobs)

| KPI | Definition | Unit | Collection point | Baseline / target | Owner |
|---|---|---|---|---|---|
| Turns at once | `chat.turn` jobs running at the same time in one process | count | `/metrics` `lighthouse_worker_jobs_running` | before: 1 (the process-wide lock); target `worker.max_concurrent` per worker | Lead |
| First event delay | Time from `POST /api/chat` to the turn's first agent event on the page | ms | `request_timing` (PF0) and the turn's first `chat_turn_event` | target under 1 s more than before (queue plus the 0.15 s read) | Lead |
| Turns finished unseen | Turns that ended while nobody followed them, then shown on return | count per day | job store (`chat.turn`, succeeded) against streams closed early | baseline from the first team rehearsal; each one is a reply that was kept instead of lost | Lead |
| Stopped turns | `chat.turn` jobs ended `cancelled` | count per day | job store (`notice_code` `job_cancelled`) | baseline from the first rehearsal | Lead |

### Acceptance of the background jobs (Q14, spec-async-jobs)

Measured on the local stack (local Postgres as the job queue, workers as separate processes), 2026-12-22, with
`python3 scripts/jobs_acceptance.py` (worker checks of 2 s, `platform.probe`) and a browser run as a developer. The
client's workspace is measured with PF9 (same script, profile with the Lakebase ops store).

| KPI | Definition | Unit | Collection point | Baseline / target; measured | Owner |
|---|---|---|---|---|---|
| Blocking requests | Requests that keep the browser waiting over 1 s, outside reads of large pages | count per run | browser network log (Playwright `requestfinished` timing); PF0 `request_timing` | target 0 actions; measured 0 of 106 calls were actions over 1 s; one read over 1 s (`GET /api/review/queue`, 1.4 s, cold; X-66) | Lead |
| Start answer | Time from a start (Playground run, evaluation, Studio draft) to its `202` with the job | ms | browser run | target under 1 s; measured 35, 80, 180 | Lead |
| Jobs lost | Jobs without an end state after an API restart or a worker kill | count | `job` (the script's `lost`) | target 0; measured 0 of 30 (worker killed with 4 running, picked again within 12 s at a 10 s heartbeat) and 0 of 20 (API restarted with 8 running, all 8 handed back and finished); before the Q14 fix a restart lost all 20 | Lead |
| Worker throughput | Jobs finished per minute, 50 jobs of 2 s, 8 at once per worker | jobs/min | `scripts/jobs_acceptance.py --scenario scaling` | rises with workers; measured 199 (1 worker), 470 (3 workers) | Lead |
| Queue wait | Time from queued to started, p50 / p95, same run | s | same | measured 6.2 / 10.4 (1 worker), 1.9 / 2.0 (3 workers) | Lead |
| Fairness | Median wait of a second person who queues 10 jobs after a first person's 40, one worker | s | `--scenario fairness` | measured 10.2 without a per-person limit (queue order), 3.4 with `per_person: 4` (the first person's 9.7) | Lead |
| Jobs handed back | Running jobs a stopping worker returns to the queue (deploy, restart) | count | `/metrics` `lighthouse_worker_jobs_finished_total{status="handed_back"}`; job event `handed_back` | every one finished by the next worker; none counted as a lost attempt | Lead |
| Jobs waiting | Jobs queued for any worker, by kind (0 when none; jobs held back by fair use included): the number to add workers on | gauge | `/metrics` `lighthouse_worker_jobs_queued` (read from the store on its own thread, every worker's queue; no sample means the store did not answer) | alert or scale when it stays above the workers' `max_concurrent` for minutes | Lead |
| Cancelled jobs restarted | Jobs a person cancelled that a stopping worker handed on and the next one started again | count | job events (`cancelled` after `cancel_requested`, never `handed_back`); `tests/test_worker.py` | 0 (before the Q14 review: possible when the stop came before the next cancel check) | Lead |
| Finish notices | Jobs a person started that ended with one visible notice and a line in Activity | count | browser run | measured 3 of 3 (Playground run, evaluation, Studio draft) while the person used other pages | Lead |

### Platform operations as jobs and schedules (Q10, spec-async-jobs)

| KPI | Definition | Unit | Collection point | Baseline / target | Owner |
|---|---|---|---|---|---|
| Schedule rounds | Rounds of each worker schedule (`gateway.check`, `usage.collect`), by how they ended (`ok` or the error's type) | count per hour | worker metrics `lighthouse_worker_schedule_runs_total{schedule,status}`; `schedule_run.last_status` (ops_0002) | baseline local: rounds at the profile's interval while the worker is awake; target: no error status twice in a row | Lead |
| Schedule round failures | Rounds that raised | count per day | log event `schedule round failed` (`error_type`) | target 0; one is investigated from the worker log | Lead |
| Rounds run twice at once | Rounds of one schedule started while the last still ran | count | `tests/test_schedules.py`, `tests/test_postgres_worker.py` (claim refuses while running) | target 0 | Lead |
| Approval evidence recorded in the app | Approvals whose evidence job could not be queued, so the app recorded it itself | count per day | log event `release_evidence_not_queued` (`error_type`) | target 0 with an operational store; every approval has its `release_decision` row either way | Lead |
| API loop threads | Daemon threads in the API process that run on a timer (gateway check, Kong usage collection) | count | code (`api/services.py`, `api/app.py`); `tests/test_schedules.py` | baseline 2 before Q10; target 0 (both are worker schedules) | Lead |
| Age of a schedule's last round | Time since each schedule last started and since it last ended `ok` | s | `schedule_run.last_started`, `last_finished`, `last_status` (`lighthouse platform ops status`, the Doctor later) | target under twice the schedule's interval while a worker is awake | Lead |
| Approval evidence jobs failed | `release.record` jobs that ended failed after their retries, or `job_incomplete` when a part was not written | count per day | `job` rows (kind `release.record`, status `failed`, `notice_code`); log `release_decision_recording_incomplete`; Activity from Q5 | target 0 | Lead |

### Background jobs: worker on Databricks (Q3b, ADR-048)

| KPI | Definition | Unit | Collection point | Baseline / target | Owner |
|---|---|---|---|---|---|
| Worker probe wake-up | Time from a job's enqueue to its start on an idle worker (one clock: the job rows) | ms, p50/p95 | `python -m lighthouse_worker.probe` / `scripts/worker.py probe`; log `kpi_name` `worker_probe` | local Postgres 115/153 ms (NOTIFY); Lakebase from a laptop 9.9/10.1 s (8 connections a job at 270 ms); target in region under 1 s, not yet measured | Lead |
| Worker probe throughput | Probe jobs (50 ms each) per second, first enqueue to last finish, one worker | jobs/s | same probe | local Postgres 51; Lakebase from a laptop 0.2; target in region at least 10 | Lead |
| Store connections per job | Short connections the job store opens for one job (enqueue to success) | count | probe with a counting `OpsStore.connect` (Q3b) | 8; each costs several round trips on a remote store, so a pool is the next step if the in-region numbers miss their target | Lead |
| Lakebase credential calls | Credentials asked of Databricks per worker | calls per 40 min | `OpsStore._password` (reused for `TOKEN_REUSE_SECONDS`) | 1 per 40 min per process (before Q3b: 1 per connection) | Lead |
| Pooled host refused | Ops-store connections attempted on a `-pooler` host | count | `ConfigurationError` at connect | 0 (refused by design: the pooler drops NOTIFY, PgQueuer's listener check fails) | Lead |

### Module boundaries (Q12, ADR-049)

| KPI | Definition | Unit | Collection point | Baseline / target | Owner |
|---|---|---|---|---|---|
| Broken import contracts | Contracts `lint-imports` reports broken | count | `tests/test_module_boundaries.py` (pytest, CI) | baseline 0 of 1 (core never imports the API, 169 files, after moving 3 pieces into core); target 0 | Lead |
| Web paths outside the schema | Paths the web client calls that the OpenAPI schema does not define | count | `tests/test_module_boundaries.py` | baseline 0 of 126; target 0 | Lead |
| Typed request bodies | Client calls whose request body is typed from the schema (`send<"Model">`) | count of 45 request models | `apps/lighthouse_demo/web/src/api.ts` | baseline 8; target all 45 as the client is touched | Lead |
| Typed responses | Routes whose response has a model in the schema | count of 149 operations | `openapi.json` | baseline 0; target: new and changed routes declare one | Lead |


### Polling under control (PF2, `docs/spec-performance.md`)

| KPI | Definition | Unit | Collection point | Baseline / target | Owner |
|---|---|---|---|---|---|
| Idle API calls | API calls from one idle visible tab outside Evaluations, per 5 minutes | count | browser network log / access log; `src/lib/poller.test.ts` (idle) | baseline 15 `/api/evals/jobs` calls (20 s timer on every page); target 0 | SDE3 |
| Hidden-tab calls | Job and job-log polls from a hidden tab, per 5 minutes | count | `poller.test.ts` (hidden tab); browser network log | baseline 15 idle, 150 with a running job; target 0 | SDE3 |
| Overlapping polls | Job or job-log polls started while the previous one is still open | count | `poller.test.ts` (slow response) | baseline possible (fixed timers, no in-flight guard); target 0 | SDE3 |
| Progress interval | Time between job-list polls while an evaluation runs | s | `poller.test.ts` (active job); `ACTIVE_POLL_MS` | baseline 2 s; target 2-5 s (3 s) | SDE3 |
| Failing-poll notice | Consecutive failed polls before the user sees a catalogued notice; wait between retries | count; s | `poller.test.ts` (failures) | baseline never (errors were swallowed); target notice after 3, wait doubles up to 60 s | SDE3 |

### Smaller first load (PF6, `docs/spec-performance.md`)

| KPI | Definition | Unit | Collection point | Baseline / target | Owner |
|---|---|---|---|---|---|
| Initial JavaScript | JavaScript `index.html` loads before anything else (entry and modulepreload), raw and gzip | bytes | `npm run build` (`scripts/bundle-budget.mjs`, budget in `bundle-budget.json`); CI `test` | baseline 1,284,811 raw / 359,469 gzip (one bundle, 2026-12-20); budget half of that (642,405 / 179,734); 2026-12-22: 300,223 / about 90,800 | SDE3 |
| First-load JavaScript transferred | JavaScript bytes on the wire, cold cache, until Home is idle | bytes | browser (Playwright `request.sizes()`, network log) | baseline 1,284,811 (sent uncompressed); target less than half; local 2026-12-22: 78,610 for a developer, 175,230 for an org admin (Home's charts) | SDE3 |
| Compressed asset share | `/assets` responses sent with `Content-Encoding` br or gzip, of those the browser accepted it for | percent | response headers (`tests/test_first_load.py`); access log | baseline 0; target 100 for JS, CSS and SVG | SDE3 |
| Page code load failures | Pages whose code did not arrive after its retry (the "This page could not be loaded" notice) | count | browser console / notice code `page_load_failed` | 0 outside a redeploy | SDE3 |

### Review queue asked once (X-66, PF4 follow-up)

| KPI | Definition | Unit | Collection point | Baseline / target | Owner |
|---|---|---|---|---|---|
| Review queue calls per page | `GET /api/review/queue` calls when Home or Review & publish opens (left panel's count included) | count | browser network log (Playwright, `request` events); `src/lib/shared.test.ts` | baseline 2 for a person who decides (panel and page), 1 for a viewer; target 1; reached locally 2026-12-22 for a reviewer, a developer and an org admin (viewer 1, unchanged) | SDE3 |
| Waiting count after a decision | Whether the left panel's count is current after a decision, publish or Refresh, without a page change | yes/no | `reviewQueueChanged()` (`src/lib/reviewQueue.ts`); `tests/test_review_queue_once.py` | baseline no (updated on the next page change); target yes | SDE3 |

### People page (PF5, `docs/spec-performance.md`)

| KPI | Definition | Unit | Collection point | Baseline / target | Owner |
|---|---|---|---|---|---|
| People page statements | Statements one `GET /api/access/orgs/{org}/people` runs, by who asks | count | `Server-Timing` / `request_timing`; `perf_probe.py --scenario people`; `tests/test_postgres_people_page.py` | local baseline 6 (org admin), 7 (developer), 10 (superadmin), growing with inactive admins; target fixed whatever the number of admins: 5, 5, 6 (reached locally 2026-12-22), 6 with search text | SDE3 |
| Active-admin check | Statements of one `has_active_org_admin` | count | `tests/test_postgres_people_page.py` | baseline 1 + one per admin binding read before an active admin, and run twice per People request for a superadmin; target 1, once per request | SDE3 |
| People page latency | p95 of the People route, warm | ms | `perf_probe.py --scenario people` | target at most 2 s on the client's workspace (PD-4, PF9) | SDE3 |

### Lighter start (PF4, `docs/spec-performance.md`)

| KPI | Definition | Unit | Collection point | Baseline / target | Owner |
|---|---|---|---|---|---|
| Calls before the shell | API calls the UI waits for before the shell (left panel and Home) can show | count | browser network log; `scripts/perf_probe.py --scenario start` | baseline 2 (`/auth/providers`, `/api/me`); target 1 (`/api/bootstrap`), reached locally 2026-12-22 | SDE3 |
| Home shell time | From navigation to Home's heading visible, signed in, warm | ms | browser trace (Playwright, `#main h1`); `perf_probe.py` for the start call | local baseline p50 127 ms, after 129 ms (each call costs a few ms locally); target at most 2 s on the client's workspace (PD-4, PF9) | SDE3 |
| Model list fetches | `/api/models` calls per page load | count | browser network log; `src/lib/shared.test.ts` | baseline 2 (shell and Home); target 1, and 0 on pages that show no models | SDE3 |
| Home calls for switched-off features | Home calls to routes of a feature that is off | count | `src/lib/homeLoads.test.ts`; `feature_disabled` responses | baseline possible (loaders started before the feature map arrived); target 0 | SDE3 |
| Home calls cancelled on leaving | Card calls still running when a person leaves Home that are aborted | count | browser network log (`net::ERR_ABORTED`); `src/lib/abortScope.test.ts` | baseline 0 (they ran on and were dropped); locally 11 of 11 aborted | SDE3 |
| Liveness cost | Configuration reads, credential builds and database probes of one `GET /api/health` | count | `tests/test_ui_start.py`; `perf_probe.py` (`stmts`: only the session cookie's, or 0 without one) | baseline 1 configuration refresh per TTL, a credential build and a Lakebase probe per call; target 0 (moved to `/api/health/deep`) | SDE3 |

### Session end while a page is open (X-69)

| KPI | Definition | Unit | Collection point | Baseline / target | Owner |
|---|---|---|---|---|---|
| Pages left open after the session ended | Page changes a person can still make inside the app after their session ended (expired, or signed out in another tab), access control enforced | count | browser run (enforce mode); `src/lib/session.test.ts` | baseline unlimited (every page showed a "Please sign in" notice until a reload); target 0: the first refused call opens the sign-in page; measured 0 locally, 2026-12-22 | Lead |
| Session checks per refusal burst | `/api/me` calls after a page's calls are refused together | count | `src/lib/session.test.ts` | target 1 per burst (ten refused calls check once) | Lead |
| Other tabs after a sign-out | Open tabs of the app that still show it after the person signs out in one tab | count | browser run, two tabs | baseline every other tab until its next call; target 0 within 3 s; measured 0 locally | Lead |
| Another person's page | Tabs still showing a page loaded for the previous person after another person signs in in the same browser | count | browser run, two tabs; `src/lib/session.test.ts` (`afterCheck`) | target 0: the tab reloads as the new person; measured 0 locally | Lead |
| Return after signing in again | The person lands on the page they were on when the session ended | yes/no | browser run | target yes (only paths on this app, as the server's `safe_next`); measured yes, twice | Lead |

### Job limits set in the app (X-68, ADR-051)

| KPI | Definition | Unit | Collection point | Baseline / target | Owner |
|---|---|---|---|---|---|
| Time for a saved limit to apply | From **Save limits** to the API and every worker using the new value | seconds | `job_limits_saved` log; `LiveJobLimits` time to live | baseline: a deployment and a restart; target: at once in the API, ≤ 15 s in workers on Postgres (≤ 10 min on a SQL warehouse); measured at once in the API locally, 2026-12-22 | Lead |
| Limit saves | Saves and resets on the *Job limits* page | count per week | `kpi_name=job_limit_saves`; access audit `jobs.limits.manage` | informational | Lead |
| Limits refused | Saves refused because a value is outside its bounds or a kind is unknown (nothing changed) | count | API 422/404 on `/api/platform/job-limits/{kind}` | informational; target 0 values saved outside the bounds | Lead |
| Worker size from the app | Workers that started with `max_concurrent` saved in the app | count | `kpi_name=worker_max_concurrent` at worker start | informational | Lead |


### Lakebase conversation store (PF7, `docs/spec-performance.md`)

| KPI | Definition | Unit | Collection point | Baseline / target | Owner |
|---|---|---|---|---|---|
| Effective conversation store | The store the app runs with: `requested`, `in_use`, `fallback`, `reason` | label | `GET /api/health/deep` → `conversation_store`; Doctor *conversation store* | baseline: SQLite on Databricks without a sign (no `PGHOST` from an autoscaling project); target: Lakebase, no fallback | Lead |
| Store fallbacks | App starts that fell back to SQLite | count | `session_store_fallback` log (error category `session_store`) | target 0 | Lead |
| Conversations kept over a restart | Conversations still there after a controlled app restart | yes/no | runbook A7 check | measured 2026-12-22 against Lakebase from a laptop (written, read back by two later processes); target yes on the client's workspace | Lead |

### Deploy settings (X-70)

| KPI | Definition | Unit | Collection point | Baseline / target | Owner |
|---|---|---|---|---|---|
| Deploys refused for an empty app setting | `bundle run` failing with "Must specify environment variable source" | count | deploy output | baseline: every deploy with the default features (2026-12-22); target 0 (`lh_env.py render` refuses an empty setting first) | Lead |
| Bundle upload size | Files the bundle uploads with the app's code | MB | `databricks bundle deploy` output | baseline: incl. 12 MB of hand-over zips; target: app code only (`handover/` excluded) | Lead |

### Lakebase access for the app (X-71)

| KPI | Definition | Unit | Collection point | Baseline / target | Owner |
|---|---|---|---|---|---|
| Conversation store fallbacks after a deploy | Deploys whose `/api/health/deep` `conversation_store` shows `fallback: true` with an access reason (password authentication, `InsufficientPrivilege`) | count | health check after the deploy (runbook A7) | baseline 1 of 1 (PF7 on the Lead's workspace, fixed by hand); target 0 after `grant-app --apply` | Lead |
| Hand-over steps left | Steps `grant-app` still reports after `--apply` | count | `lighthouse platform lakebase grant-app` (logged `left`) | target 0; more means objects of another person (counted in a note) | Lead |

### Web UI file serving (X-73)

| KPI | Definition | Unit | Collection point | Baseline / target | Owner |
|---|---|---|---|---|---|
| Files served from outside the built UI | Requests to the web UI answered with a file that is not part of the build | count | `tests/test_first_load.py` (raw request paths) | baseline: possible (found in the code review of 2026-12-23); target 0 | Lead |

### CI time (X-102)

| KPI | Definition | Unit | Collection point | Baseline / target | Owner |
|---|---|---|---|---|---|
| Time to a `test` result | Start of the workflow run to the end of its `test` job | minutes | GitHub Actions run of a pull request | baseline 5m19s (#217, 2026-12-23); target under 3 min | Lead |
| Test run on a developer machine | `pytest` time in `check_before_pr.py` | seconds | its pytest line | baseline 142 s (one 10-core machine, 2026-12-23); target under 60 s | Lead |
| Tests that reach a real workspace | Tests that sign in to or call a Databricks workspace | count | `tests/conftest.py` cuts the config off; `tests/test_test_isolation.py` | baseline: several API and worker tests with a configured developer machine; target 0 | Lead |

### Load balancer sign-in (X-74)

| KPI | Definition | Unit | Collection point | Baseline / target | Owner |
|---|---|---|---|---|---|
| Sign-ins with another load balancer's token | Sign-ins accepted from a token that does not name `access.alb_arn` | count | `tests/test_access_signin.py`; refusals are logged as `access_session_unresolved` or shown as `identity_rejected` | baseline: accepted (code review of 2026-12-23); target 0 | Lead |

### CSRF check on the first request (X-75)

| KPI | Definition | Unit | Collection point | Baseline / target | Owner |
|---|---|---|---|---|---|
| Changes accepted without the security token | State-changing `/api` requests that ran without a matching `lh_csrf` token, with access control on | count | `tests/test_access_signin.py`; refusals are `csrf_failed` answers | baseline: possible on the request that started a proxy session (code review of 2026-12-23); target 0 | Lead |

### Recent traces by organization (X-76)

| KPI | Definition | Unit | Collection point | Baseline / target | Owner |
|---|---|---|---|---|---|
| Traces of another organization listed | Rows of *Observability → Traces* belonging to a run whose prompt the person cannot see, with access enforced | count | `tests/test_api_traces.py` | baseline: every organization's latest traces (code review of 2026-12-23); target 0 | Lead |

### Datasets of an evaluation (X-77)

| KPI | Definition | Unit | Collection point | Baseline / target | Owner |
|---|---|---|---|---|---|
| Datasets read across access limits | Evaluation checks or runs that read a golden dataset of another use case, or (access enforced) of another organization | count | `tests/test_access_enforcement.py` | baseline: possible (code review of 2026-12-23); target 0 | Lead |

### Evaluation options by organization (X-125)

| KPI | Definition | Unit | Collection point | Baseline / target | Owner |
|---|---|---|---|---|---|
| Evaluation options read across access limits | Answers of *Run evaluation* options given without sight of the prompt, or listing another organization's datasets or golden set, with access enforced | count | `tests/test_eval_options_scope.py` | baseline: possible (code review of 2026-12-24); target 0 | Lead |

### One release decision (X-91)

| KPI | Definition | Unit | Collection point | Baseline / target | Owner |
|---|---|---|---|---|---|
| Release decision implementations | Places that check evidence, build the record and write an approval or rejection | count | code review; `tests/test_release.py` | baseline: 2 (app and command line); target 1 | Lead |

### Retired versions stay retired (X-79)

| KPI | Definition | Unit | Collection point | Baseline / target | Owner |
|---|---|---|---|---|---|
| Retired versions approved or published | Approvals or publications of a prompt version tagged retired | count | `tests/test_release.py`; `approval_recorded` and `prompt_alias_moved` logs | baseline: possible (code review of 2026-12-23); target 0 | Lead |

### Complete approval evidence (X-80)

| KPI | Definition | Unit | Collection point | Baseline / target | Owner |
|---|---|---|---|---|---|
| Approvals on incomplete evidence | Approvals whose run scored part of its dataset, or lacks a required judge's answer | count | `tests/test_approval.py`; the `checks` of each approval record | baseline: possible (code review of 2026-12-23); target 0 | Lead |
| Lakebase faults without a named step | Failed Lakebase connections that end in an unnamed fallback, or a semantic cache that takes conversations to SQLite with it | count | `tests/test_lakebase_connection.py`; `/api/health/deep` `conversation_store` (`step`, `cache_fallback`) | baseline: possible (client workspace, 2026-12-23); target 0 | Lead |
| Golden records lost to a failed edit | Records missing from a golden dataset after an edit that did not save | count | `tests/test_dataset_edit_keeps_records.py`; log `dataset_edit_not_restored` | baseline: possible (code review of 2026-12-23); target 0 | Lead |
| Lakebase setup gaps found only after deploy | Things the app needs on a Lakebase project (database, role, schema owner, `vector`) that are first noticed as a fallback in health | count | `lighthouse platform lakebase check` before the first use; `tests/test_lakebase_check.py` | baseline: all of them (no check before X-104); target 0 | Lead |
| Line-of-business wording in the agent core | Words of one line of business (claims, examiner, case ID formats and the like) in `agents/core` | count | `tests/test_copilot_behaviour.py` | baseline: claims patterns and messages (design review of 2026-12-23); target 0 | Lead |
| Decision wording that passes the guardrail | Sentences of the listed decision wordings (negated, adverb, entitlement, disclaimer beside a decision) that reach the user | count | `tests/test_non_decision_wording.py`; guardrail notes of chat turns | baseline: negated, adverb and entitlement wording passed (code review of 2026-12-23); target 0 for the listed wordings | Lead |
| Log fields lost | Fields a log call passes that do not reach its line | count | `tests/test_logging_rule.py`, `tests/conftest.py`; `lighthouse.dropped_fields` in a line | baseline: 141 of 298 calls lost at least one; target 0 | Lead |
| Slow outside calls | `slow_call` lines per hour by `call_kind` | 1/h | application log | baseline: not measured before; target: set after a week on a client workspace | Lead |
| Warehouse round trips per read | Statements sent to the warehouse for one read on a connection used in the last 2 minutes | count | `tests/test_warehouse_reads.py`; `db_connect` and `sql` spans | baseline: 2 (test query and read); target 1 | Lead |
| Registry calls per prompt list | MLflow calls for one cold load of the Prompt Registry, by number of prompts and versions | count | `mlflow` spans; `tests/test_prompt_reads.py` | baseline: 79 for 8 prompts on the local stack; now 35; target 1 + 2 per prompt (1 + 1 where a search answers aliases) | Lead |
| Job reads of an idle tab | Reads of jobs and of the person's access by one open, idle tab while notifications work | 1/min | `tests/test_job_routes.py`; `request` traces of `/api/jobs/stream` | baseline: 4 of each (every 15 s); target 1 (every 60 s) | Lead |
| Jobs kept across a restart | Jobs waiting at a restart that the next process runs, with an operational store | % | `tests/test_postgres_jobs.py`; `job_queue` in `/api/health/deep` | baseline 0 (jobs in memory); target 100 | Lead |
| Home's calls at once | Home's own API calls running at the same time | count | `lib/loadQueue.test.ts`; browser network view | baseline 11-12 API calls overlapping on a Home load (local, a developer); now 7: at most 4 of Home's own plus the shell's 3 | Lead |
| Test runs broken by another test's logger level | CI or local runs that fail because an earlier test left the platform logger silenced | count | CI `python` job; `tests/test_error_details.py` | baseline: 4 failed CI runs; target 0 | Lead |
| Partly queued configuration runs | Runs of a saved configuration that left some of its evaluations queued and some refused | count | `tests/test_eval_config.py`, `tests/test_postgres_jobs.py` | baseline: possible at the waiting limit; target 0 | Lead |
| Chat messages sent to another conversation | Messages that went to a conversation other than the one on screen | count | `lib/chatScope.test.ts`; browser check with a stubbed chat API | baseline: 1 of 1 after browser Back; target 0 | Lead |
| Request threads held by open chat replies | API threads taken by replies that are waiting for the worker | count | `tests/test_chat_jobs.py` | baseline: one per open reply (40 is the whole default pool); target 0 while waiting | Lead |
| Store reads for a quiet reply | Conversation-store reads per second for one reply with nothing new | 1/s | `tests/test_chat_jobs.py` | baseline 6.7; target at most 1.4 | Lead |
| Cancels lost after a database error | Cancel requests a running job no longer saw because one read failed | count | `tests/test_worker.py`; log `job_cancel_check_failed` | baseline: every cancel after the first failed read; target 0 | Lead |
| Retired state told without access | Requests refused as "retired" to someone who may not change the use case | count | `tests/test_scorer_review.py` | baseline: any caller, signed in or not; target 0 | Lead |
| People file work on the event loop | Parts of a people file check or import that run on the event loop | count | `tests/test_people_import.py` | baseline 2 (reading and applying); target 0 | Lead |
| Secret forms masked | Ways of writing a secret (key=value, quoted, JSON, dictionary, escaped, cut off) that the masking removes | count of test forms | `tests/test_error_details.py` | baseline: key=value only; target all 12 forms | Lead |
| Agents the chat can run | Registered chat agents answered by their own runtime, prompt, model and tools | count | Agent Registry; `tests/test_agent_runtimes.py` | baseline 1 (every turn built the Claims Copilot); target any registered runtime | Lead |
| Settings a worker service ignores | Saved app settings (default model, grounding, cache, Genie) not applied to agents built by a worker service | count | `tests/test_agent_runtimes.py` | baseline 4; target 0 | Lead |
| Claims wording in shared agent tools | Lines of the shared Databricks and MCP tool modules that name a line of business | count | `tests/test_copilot_behaviour.py` | target 0 | Lead |
| Size of the API's service class | Lines in `api/services.py` | lines | `wc -l src/lighthouse_poc/api/services.py` | baseline 2,277; target under 500 after X-119, actual 607 (the shared properties stay) | Lead |
| Size of the API's app factory | Lines in `api/app.py` | lines | `wc -l src/lighthouse_poc/api/app.py` | baseline 1,683; target under 400 after X-123, actual 291 | Lead |

## Design review cleanups (X-95 to X-99)

| KPI | Definition | Unit | Collection point | Baseline / target | Owner |
|---|---|---|---|---|---|
| Library imports of the CLI | Modules outside the CLI that import it (the notebook helper excepted) | count | `lint-imports`, contract `library-never-imports-cli` | baseline 5, target 0 | Lead |
| Adapter name checks | Branches on an evaluation adapter's name | count | `grep -rnE "\.adapter (==\|!=)" src` | baseline 9, target 0 | Lead |
| Dialect name checks | Comparisons with a dialect's name outside `platform/dialect.py` and the engine factory | count | `tests/test_dialect_only.py` | baseline 16, target 0 | Lead |
| Known differences between the access stores | Contract cases one store fails | count | `tests/test_access_store_contract.py` (strict xfail) | 1 (a move someone else already made), target 0 | Lead |

## Web component split (X-100)

| KPI | Definition | Unit | Collection point | Baseline / target | Owner |
|---|---|---|---|---|---|
| Size of the prompt registry component | Lines in the largest file of the prompt registry page | lines | `wc -l apps/lighthouse_demo/web/src/components/{PromptRegistry.tsx,registry/*}` | baseline 2,072; target under 500, actual 473 | Lead |

## Web component split (X-129)

| KPI | Definition | Unit | Collection point | Baseline / target | Owner |
|---|---|---|---|---|---|
| Size of the use case component | Lines in the largest file of the use case and dataset pages | lines | `wc -l apps/lighthouse_demo/web/src/components/{UseCases.tsx,usecases/*}` | baseline 1,823; target under 500, actual 449 | Lead |

## Web component split (X-130)

| KPI | Definition | Unit | Collection point | Baseline / target | Owner |
|---|---|---|---|---|---|
| Size of the access pages component | Lines in the largest file of the access and organization pages | lines | `wc -l apps/lighthouse_demo/web/src/components/{AccessPages.tsx,accessPages/*}` | baseline 1,537; target under 500, actual 335 or less | Lead |

## Saved cases follow the organization (X-126)

| KPI | Definition | Unit | Collection point | Baseline / target | Owner |
|---|---|---|---|---|---|
| Saved records of another organization's dataset shown or used | Playground cases, Playground runs, scorer trials and drafts, dataset templates and prompt clones that read a dataset recorded for another organization, with access enforced | count | `tests/test_saved_cases_scope.py` | baseline: the golden set was read by all of them; target 0 | Lead |

## Typed API answers (X-132)

| KPI | Definition | Unit | Collection point | Baseline / target | Owner |
|---|---|---|---|---|---|
| Untyped places in the API client | Lines of `apps/lighthouse_demo/web/src/api.ts` that use `any` | lines | `grep -cE '\bany\b' apps/lighthouse_demo/web/src/api.ts` | baseline 41; target under 10, actual 3 | Lead |

## Typed evaluation and dashboard pages (X-131)

| KPI | Definition | Unit | Collection point | Baseline / target | Owner |
|---|---|---|---|---|---|
| Untyped places in the evaluation and dashboard pages | Lines of `Evals.tsx` and `Dashboard.tsx` that use `any` | lines | `grep -cE '\bany\b' apps/lighthouse_demo/web/src/components/{Evals,Dashboard}.tsx` | baseline 50; target under 10, actual 2 | Lead |

## Reliable timing tests (X-127)

| KPI | Definition | Unit | Collection point | Baseline / target | Owner |
|---|---|---|---|---|---|
| Test runs that fail because the machine is slow | Failures of the stuck lookup, large upload, parallel runs, stream timing, error details and schedule tests, run 20 times while full test runs keep the machine busy | count | `pytest` on their six files, repeated | baseline: several failed runs of the checks on 2026-12-24; target 0 | Lead |

## Rules follow the structure (X-137)

| KPI | Definition | Unit | Collection point | Baseline / target | Owner |
|---|---|---|---|---|---|
| Review findings about structure, speed or timing tests | Must-fix and should-fix findings that a rule of the module guides or the checklist already covers | count per 10 pull requests | pull request reviews | baseline: seen in #227, #267 and #269; target 0 | Lead |

## Lookup slots (X-138)

| KPI | Definition | Unit | Collection point | Baseline / target | Owner |
|---|---|---|---|---|---|
| Failures of the stuck-lookup test | Runs in which `test_a_stuck_lookup_runs_on_a_daemon_thread_and_frees_its_slot` fails | count per month | CI runs of `dev` and pull requests | baseline 2 (2026-12-24); target 0 | Lead |

## Concurrent person moves (X-128)

| KPI | Definition | Unit | Collection point | Baseline / target | Owner |
|---|---|---|---|---|---|
| Moves reported done that changed nothing | Person moves answered as done although another move had already taken the person | count | audit: two `person.move` entries allowed for one move | baseline: possible across two server processes; target 0 | Lead |

## Access store on Lakebase (PF8)

| KPI | Definition | Unit | Collection point | Baseline / target | Owner |
|---|---|---|---|---|---|
| Access time per request | Time a request spends reading the session, person, bindings and organizations (`access_ms` of the `request_timing` line) | ms, p50/p95 per route template | PF0 `request_timing`, `scripts/perf_probe.py` (PF9 on the client's workspace) | baseline: round trips to the SQL warehouse (seconds, 2026-12-23); target: milliseconds with `access.store: ops`, p95 within PD-4 | TL |
| Access rows that differ between the stores | Rows of the seven access tables that are missing in the operational store, differ from the platform store or are only in the operational store (before the switch) | count | `lighthouse access store move --dry-run`; the command's exit code | target 0 before the switch | TL |

## Index of prompts and experiments (PF12)

| KPI | Definition | Unit | Collection point | Baseline / target | Owner |
|---|---|---|---|---|---|
| Index age | Time since the last complete check of prompts (`checked_at` of `index_state`, kind `prompts`; it is the start of the last complete pass and moves only when a pass completes: every listed prompt read after it started, or marked as unreadable) | min | `index_state`; the result of the job `prompts.index_check` | target ≤ 5 with up to 100 prompts | TL |
| Index differences | Prompts whose stored row differed from MLflow at a check, without a mark: changes made directly in MLflow (`corrected` of the log line `prompt_index_checked` and of the job result) | count per check | log line of the check | only changes made in MLflow; 0 after a quiet period | TL |
| Differences right after Nebula's own change | Prompts `platform index status` names as differing with nobody having changed MLflow directly (X-148: MLflow's background experiment tag) | count | `platform index status`; `test_x148_…` in `tests/test_postgres_prompt_index.py` | 0 | Lead |
| Checks not complete | Rounds of the check with result `failed` (MLflow or the store unreachable) or `partial` (prompts still due) | count | `index_state` (`result`, `error_type`); the job result (`prompts_due`) | `failed` 0; `partial` only while a pass takes several rounds (a run goes on until the pass is complete or ~2 min) | TL |

