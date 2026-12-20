# 2026-12-17 (Lead: AG4 model aliases)

- The platform superadmin changes the model behind `small` and `medium` on the AI Gateway page; judges stay fixed. An agent's *Gateway access* has **Choose models**: calls to any other alias are refused by Kong.
- **After pulling:** `python3 scripts/setup_local.py` (revision 0024, and a new Kong route for `judge-alt`, which no longer shares `medium`'s).
- Checked with an isolated database and Kong 3.9.3. Not checked: the paid edition, several nodes, Databricks.
