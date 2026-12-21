# 2026-12-16 (Lead: X-22 model names)

- The logical model names are `small`, `medium`, `judge`, `judge-alt`, `alt-qwen-next` and `alt-llama`: the platform serves any
  use case, so they no longer say `claims-`. Same in Kong (`/ai/small`), the MLflow AI Gateway (`kong-small`), the Databricks
  variables' descriptions, the docs and the seed pack (renamed by script; nothing else in it changed).
- Revision 0017 renames them in existing rows, so prices, costs and quality history stay connected. MLflow runs keep the name
  they were logged with.
- **After pulling:** `python3 scripts/setup_local.py` (migration, Kong routes), then `python scripts/seed_ui_demo.py` if you use
  the MLflow AI Gateway, then restart the app. Restart your own scripts with the new names; the old ones still work.
- Evaluation runs of the three claims use cases that still wait for approval have to be run again: their files mention a model
  name in a comment, and any change there counts. Published prompts are not affected.
- Follow-up to X-20: an unchanged judge got a new version in about every second run. Fixed.
