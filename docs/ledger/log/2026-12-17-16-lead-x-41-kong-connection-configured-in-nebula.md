# 2026-12-17 (Lead: X-41 Kong connection configured in Nebula)

- *AI Gateway → Configure connection*: addresses, key, Admin API, environment name and offered models, with a test and a list of what to ask the Kong team for. Only a working connection can be saved.
- Key and token are stored encrypted (`LIGHTHOUSE_SECRETS_KEY`) and never shown again.
- Tested by moving a copy of the app from one open-source Kong to another. Not tested: paid Kong, several nodes, Databricks.
- **After pulling:** `python3 scripts/setup_local.py` (revision 0030, new secret in `.env`), then restart the app.
