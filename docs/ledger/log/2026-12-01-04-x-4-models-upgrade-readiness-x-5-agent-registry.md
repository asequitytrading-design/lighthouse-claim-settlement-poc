# 2026-12-01 (X-4 Models upgrade readiness; X-5 Agent Registry)

- X-4 merged (#27): Models page tabs Catalog and Upgrade readiness (planned preview, sample data).
- X-5 (#29): Agent Registry tables `agent`, `agent_version`, `agent_tool` (Alembic 0009, ADR-026) with
  the Claims Copilot as the default entry; Agents page = the way into agents; chat per agent with its
  conversations in a sub-panel; `chat_session.agent_id` in both conversation stores; old `#chat` links
  redirect; architecture ER updated. Local Postgres upgraded to 0009; **Databricks not migrated**:
  apply 0009 with or before the next deploy (the Agents page shows the built-in entry until then).
