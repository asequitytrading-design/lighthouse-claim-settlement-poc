# 2026-11-27 (grounded answers)

- `platform/grounding.py`: `GroundedAnswerer` answers only from retrieved passages or says
  "I do not have this information in the knowledge base." (score 0). Checks: calibrated dense
  confidence (floor 0.50, no model call below), `claims-small` answerability with citations and
  quotes, verbatim quote verification. Notebook 03 cell 4E step 6. Live: 5/5 out-of-knowledge
  questions refused, 4/4 sample questions grounded. Uncommitted.
