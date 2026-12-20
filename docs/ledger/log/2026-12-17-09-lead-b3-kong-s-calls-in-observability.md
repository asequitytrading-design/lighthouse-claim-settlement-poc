# 2026-12-17 (Lead: B3 Kong's calls in Observability)

- Every call through the local Kong lands in `gateway_usage` with its agent and the prompt version the agent reports (`X-Nebula-Prompt: <name>@<version>`). An agent's page and the AI Gateway page show its calls of the last 7 days.
- **After pulling:** `python3 scripts/setup_local.py` (revision 0023; Kong restarts once because its log now goes to `.lighthouse/kong-logs/`). A key in the URL (`?apikey=`) is refused from now on; send it as a header.
- Checked with an isolated database and Kong 3.9.3: calls made while the app was stopped arrived afterwards, once each; no key or text in the log or the table. Not checked: the paid edition, several nodes, Databricks.
