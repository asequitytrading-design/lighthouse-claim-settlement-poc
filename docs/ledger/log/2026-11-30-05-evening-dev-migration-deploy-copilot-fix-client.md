# 2026-11-30 (evening: dev migration + deploy, copilot fix, client setup with demo data; ADR-024)

- Dev: 0008 applied, main deployed and started; warm-up all `ok`. Billing (`system.billing.usage`):
  Vector Search ~96 DBU/day idle, the lockout on 11-29 came at ~133 DBU that day.
- Copilot: "What documents should a short-term disability claim file contain?" and the last-day-worked
  question got "I do not have this information" with no tool call (logs: one model call, no
  `mcp_tool_called`). `GuidanceSearchVerifier` sends such drafts back once; verifiers can set
  `withheld_answer`. KPI "Unsearched refusal".
- Client setup (ADR-024): `platform/seed_pack.py` + `lighthouse platform seed export|import`;
  `platform/access_check.py` + `lighthouse platform access-check`; notebook 00 step 0b (stops on
  MISSING with the admin request list) and step 4 (seed import); app grants with `--authoring`, the
  app experiment is created when missing; `scripts/build_handover.py` (zip from a commit, seed
  required, no LICENSE/ledger/CI/local-only scripts). Seed pack from dev: 2 prompts
  (`claim_settlement_review` v3-v4 @champion v4, `claim_evidence_request` v1-v2 @champion v2),
  4 datasets with 6 change-log versions (all with snapshots; 6 captured from Delta history),
  9 runs, 351 case results, 4 decisions, 6 app settings, usage history (501 model calls, 306
  gateway rows, 402 vector queries; imported only with `--include-usage`). Hygiene scan clean.
- Tests: offline suite + `tests/test_seed_pack.py`; seed import on local Postgres
  (`tests/test_postgres_platform.py`, 7 passed). Docs: runbook (steps 0 and 6, zip), portability
  1.3.0, metrics, CLAUDE.md rule, `seed/README.md`.
