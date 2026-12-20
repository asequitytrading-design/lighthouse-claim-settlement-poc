# 2026-11-27 (demo phase 7: rehearsal)

- Dry run on Apps found hallucinations (handoff from memory; Genie follow-up invented case IDs;
  boundary answer described another claim). Fixed: CaseFactVerifier (case IDs must come from this
  turn's tool results; one corrective round, then withheld), follow-up rule, handoff fallback
  returns real case facts, DecisionQuestionGuardrail (human-examiner sentence first).
- `docs/demo-script.md` (10 steps, timings, fallbacks), `apps/lighthouse_demo/fallback/*.png`,
  `demo_env.py up --deploy`; dev target pins genie_space_id, warehouse_id, session_store=lakebase.
- Monday: `python scripts/demo_env.py up --deploy` 30 min before; `down` after. Everything DOWN now.
