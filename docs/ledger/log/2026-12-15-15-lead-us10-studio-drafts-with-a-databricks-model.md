# 2026-12-15 (Lead: US10 studio drafts with a Databricks model)

- `databricks-qwen35-122b-a10b` gave 3 of 12 usable scorer drafts with the studio's answer cap and 7 of 12 with four times
  the cap; the local model gives 12 of 12. Its thinking uses up the answer length and cannot be switched off.
- Golden-record drafting was not run there. Only model endpoints were called; nothing else was started on Databricks.
- Details and limits: `docs/spec-use-case-studio.md`, *US10 findings*. No code changed.
