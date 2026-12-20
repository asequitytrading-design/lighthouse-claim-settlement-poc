# 2026-12-15 (Lead: X-18 approval check and agent entries)

- The approval check `spec_unchanged` no longer counts the `agent:` entry of an evaluation spec. Earlier runs of
  `claim_intake_triage` and the two studio prompts can be approved again without a new evaluation.
- Any other change in the file still blocks the approval. A run made while the entry was counted needs a new evaluation.
