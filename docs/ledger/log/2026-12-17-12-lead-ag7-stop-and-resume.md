# 2026-12-17 (Lead: AG7 stop and resume)

- An administrator stops an agent's model calls on its *Gateway access* (**Stop calls**, optional reason) and resumes them there. Kong refuses the agent on every alias; the chat and the studio refuse it too. A *paused* agent is stopped as well.
- **After pulling:** `python3 scripts/setup_local.py` (revision 0025).
- Checked with an isolated database and Kong 3.9.3. Not checked: the paid edition, several nodes, Databricks.
