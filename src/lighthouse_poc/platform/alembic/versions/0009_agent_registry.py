"""Agent Registry: agents, their versions and tools; the Claims Copilot as the default entry (ADR-026)

Revision ID: 0009_agent_registry
Revises: 0008_eval_dataset_snapshot
Create Date: 2026-12-01

The Agents page is the way into every agent (the left panel no longer lists agents one by one):
  <mkt>.agent          one row per registered agent (identity, owner, use case, status, runtime,
                       interface, published version, default flag)
  <mkt>.agent_version  what each version is made of (prompt + alias, model, judge, evaluation spec,
                       guardrails, the release decision that published it)
  <mkt>.agent_tool     the tools of each version (backend kind, the workspace feature it needs)
Relationships are logical keys (see lighthouse_poc.platform.agent_registry): use_case, model_catalog,
release_decision, the prompt registry and the conversation store's chat_session.agent_id.

Data migration in the same revision: the Claims Copilot (version 1 and its four tools) is inserted when
missing, so a workspace always has its default entry; rows that already exist are never overwritten
(an edited entry survives a re-run). Configuration only: no prompt text, no person (created_by is the
seed placeholder).
"""
from lighthouse_poc.platform.agent_registry import (AGENT_COLUMNS, SEED_USER, TOOL_COLUMNS, VERSION_COLUMNS,
                                                    seed_rows)
from lighthouse_poc.platform.dialect import PostgresDialect
from lighthouse_poc.platform.migrations import per_dialect, run_sql
from lighthouse_poc.platform.sql import literal

revision = "0009_agent_registry"
down_revision = "0008_eval_dataset_snapshot"
branch_labels = None
depends_on = None

DELTA = "TBLPROPERTIES ('delta.columnMapping.mode' = 'name')"
KEYS = {"agent": ["agent_id"], "agent_version": ["agent_id", "version"],
        "agent_tool": ["agent_id", "version", "tool_name"]}
COLUMNS = {"agent": AGENT_COLUMNS, "agent_version": VERSION_COLUMNS, "agent_tool": TOOL_COLUMNS}


def _braces(sql: str) -> str:
    return sql.replace("{", "{{").replace("}", "}}")      # values pass through the placeholder renderer


def _insert_missing(table: str, row: dict, quote, now: str) -> str:
    """INSERT ... SELECT ... WHERE NOT EXISTS on the key: re-runnable, never overwrites (both dialects)."""
    columns = COLUMNS[table] + ["created_by", "created_at"] + (["updated_at"] if table == "agent" else [])
    values = [quote(row[c]) for c in COLUMNS[table]] + [quote(SEED_USER), now] + ([now] if table == "agent" else [])
    key = " AND ".join(f"{k} = {quote(row[k])}" for k in KEYS[table])
    return (f"INSERT INTO {{mkt}}.{table} ({', '.join(columns)})\n"
            f"SELECT {_braces(', '.join(values))}\n"
            f"WHERE NOT EXISTS (SELECT 1 FROM {{mkt}}.{table} WHERE {_braces(key)})")


def _seed(table: str) -> list:
    pg = PostgresDialect()
    return [per_dialect(databricks=_insert_missing(table, row, literal, "current_timestamp()"),
                        postgres=_insert_missing(table, row, pg.literal, "now()"))
            for row in seed_rows()[table]]


def upgrade() -> None:
    run_sql(
        """CREATE TABLE IF NOT EXISTS {mkt}.agent (
        agent_id STRING NOT NULL COMMENT 'Stable identifier, e.g. claims_copilot (chat_session.agent_id)',
        display_name STRING NOT NULL,
        description STRING,
        agent_type STRING NOT NULL COMMENT 'assistant | workflow',
        use_case_id STRING COMMENT 'Use case it serves (use_case.use_case_id = request tag lh_use_case)',
        owner_team STRING COMMENT 'Owning team (a team, not a person)',
        risk_tier STRING COMMENT 'low | medium | high',
        status STRING NOT NULL COMMENT 'draft | live | paused | retired',
        current_version INT COMMENT 'Published agent_version.version',
        is_default BOOLEAN NOT NULL COMMENT 'Opened from Home and from links without an agent',
        runtime STRING NOT NULL COMMENT 'Code entry point that runs it, e.g. lighthouse_poc.agents.claims_copilot',
        interface STRING NOT NULL COMMENT 'chat',
        created_by STRING NOT NULL, created_at TIMESTAMP NOT NULL, updated_at TIMESTAMP NOT NULL,
        CONSTRAINT agent_pk PRIMARY KEY (agent_id)
    ) COMMENT 'Agent Registry: registered agents (ADR-026)'
    """ + DELTA,
        """CREATE TABLE IF NOT EXISTS {mkt}.agent_version (
        agent_id STRING NOT NULL COMMENT 'agent.agent_id',
        version INT NOT NULL,
        prompt_name STRING NOT NULL COMMENT 'Prompt short name; resolved with the profile prefix',
        prompt_alias STRING NOT NULL COMMENT 'Alias loaded at run time, e.g. champion',
        model_key STRING COMMENT 'model_catalog.model_key; NULL = the app setting default_model',
        judge_model_key STRING COMMENT 'model_catalog.model_key of the LLM judge',
        eval_spec STRING COMMENT 'Evaluation spec, config/evals/<eval_spec>.yaml',
        guardrails_json STRING COMMENT 'JSON array of guardrail statements',
        status STRING NOT NULL COMMENT 'draft | published | retired',
        release_decision_id STRING COMMENT 'release_decision.decision_id that published this version',
        notes STRING,
        created_by STRING NOT NULL, created_at TIMESTAMP NOT NULL,
        CONSTRAINT agent_version_pk PRIMARY KEY (agent_id, version)
    ) COMMENT 'Agent Registry: what each agent version is made of'
    """ + DELTA,
        """CREATE TABLE IF NOT EXISTS {mkt}.agent_tool (
        agent_id STRING NOT NULL, version INT NOT NULL COMMENT 'agent_version (agent_id, version)',
        tool_name STRING NOT NULL,
        label STRING NOT NULL,
        purpose STRING,
        backend_kind STRING NOT NULL COMMENT 'managed_mcp | mcp_server | builtin',
        required_feature STRING COMMENT 'uc_functions | vector_search | genie | none',
        position INT,
        created_by STRING NOT NULL, created_at TIMESTAMP NOT NULL,
        CONSTRAINT agent_tool_pk PRIMARY KEY (agent_id, version, tool_name)
    ) COMMENT 'Agent Registry: tools of each agent version'
    """ + DELTA,
        *_seed("agent"), *_seed("agent_version"), *_seed("agent_tool"),
    )


def downgrade() -> None:
    run_sql("DROP TABLE IF EXISTS {mkt}.agent_tool", "DROP TABLE IF EXISTS {mkt}.agent_version",
            "DROP TABLE IF EXISTS {mkt}.agent")
