# 2026-12-15 (Lead: US11 studio in the Agent Registry)

- Two entries, because an agent runs one prompt: **Scorer Studio** and **Golden Record Studio**. They open on the Use
  cases page. No revision; after a pull, `python3 scripts/setup_local.py` registers them.
- New: `lighthouse platform agents sync --new-only`, which leaves registered agents as they are.
- On a workspace already at 0016, run that command once. Not run on Databricks.
