# 2026-12-17 (Lead: AG2 agents and keys in the AI gateway)

- Saving or retiring an agent writes Kong at once; a check every 60 s repairs differences. *Gateway access* on an agent creates, replaces and removes its key (shown once); the AI Gateway page lists every agent's state.
- **After pulling:** `python3 scripts/setup_local.py` (revision 0022). The app then adds your agents to the local Kong by itself; `LIGHTHOUSE_GATEWAY_ADMIN=none` in `.env` switches it off.
- Checked with an isolated database and open-source Kong 3.9.3. Not checked: the paid edition, several Kong nodes, Databricks.
