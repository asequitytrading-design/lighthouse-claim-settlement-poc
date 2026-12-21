# 2026-11-27 (demo phase 1: claims data and MCP tools; ADR-018)

- Revision 0005 applied to dev: `dev_<user>_ai_claims` (claim_case 40, claim_document 160,
  `get_claim_case`). Genie space "Lighthouse claims (dev_<user>)" (ID in the local bundle overrides; a duplicate created by the first lookup was trashed).
- `agents/` package: core tool contract, MCP client, Databricks MCP tools, claims copilot tool set.
  Live via managed MCP: case lookup (and not found), guidance (off-topic refused), Genie (SQL +
  answer). Tool calling 32/32 across 4 models. 297 tests offline.
