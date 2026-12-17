"""Agent and prompt name on gateway usage (ADR-039, item B3)

Revision ID: 0023_gateway_usage_agent
Revises: 0022_gateway_agent
Create Date: 2026-12-17

Kong's log names the agent behind a key and the prompt version the agent reports. ``gateway_usage`` gets both, and
the views show them for calls no application recorded (agents that run outside the platform). New columns come last:
Postgres replaces a view only when its existing columns stay as they are. No existing row changes.
"""
from lighthouse_poc.platform.migrations import column_exists, run_sql

revision = "0023_gateway_usage_agent"
down_revision = "0022_gateway_agent"
branch_labels = None
depends_on = None

V_GATEWAY_USAGE = """CREATE OR REPLACE VIEW {obs}.v_gateway_usage
        COMMENT 'Gateway requests (local copy of system.ai_gateway.usage) with Lighthouse tags' AS
        SELECT gateway_request_id, event_time, event_date, event_id, use_case_id, purpose,
               environment, activity, prompt_version, run_id, model_key, model_service,
               destination_model, api_type, requester, status_code, latency_ms,
               time_to_first_byte_ms, input_tokens, output_tokens, total_tokens{agent_usage}
        FROM {obs}.gateway_usage"""

V_MODEL_CALL_COST = """CREATE OR REPLACE VIEW {obs}.v_model_call_cost
        COMMENT 'One row per model call: our event + gateway record, tokens, latency, status and cost' AS
        WITH service_key AS (
            SELECT model_service, min(model_key) AS model_key, min(task) AS task
            FROM {mkt}.v_model_catalog_current GROUP BY model_service
        ), calls AS (
            SELECT coalesce(i.event_time, g.event_time) AS event_time,
                   coalesce(i.event_id, g.event_id) AS event_id,
                   g.gateway_request_id,
                   coalesce(i.environment, g.environment) AS environment,
                   coalesce(i.use_case_id, g.use_case_id, 'unattributed') AS use_case_id,
                   coalesce(i.purpose, g.purpose, 'unknown') AS purpose,
                   coalesce(i.activity, g.activity, 'unknown') AS activity,
                   coalesce(i.model_key, g.model_key) AS recorded_model_key,
                   coalesce(i.model_service, g.model_service) AS model_service,
                   g.destination_model, g.api_type, i.task AS recorded_task,
                   {prompt_name}, coalesce(i.prompt_version, g.prompt_version) AS prompt_version,
                   coalesce(i.run_id, g.run_id) AS run_id, i.trace_id, i.case_id,
                   coalesce(g.status_code, CASE WHEN i.status = 'ok' THEN 200 ELSE 500 END) AS status_code,
                   i.error_category,
                   coalesce(g.latency_ms, i.latency_ms) AS latency_ms,
                   coalesce(g.input_tokens, i.input_tokens, 0) AS input_tokens,
                   coalesce(g.output_tokens, i.output_tokens, 0) AS output_tokens,
                   g.gateway_request_id IS NOT NULL AS gateway_confirmed,
                   i.event_id IS NOT NULL AS app_recorded{agent_call}
            FROM {obs}.model_invocation i
            FULL OUTER JOIN {obs}.v_gateway_usage g ON g.event_id = i.event_id
        )
        SELECT c.event_time, CAST(c.event_time AS DATE) AS event_date,
               date_trunc('HOUR', c.event_time) AS event_hour,
               c.event_id, c.gateway_request_id, c.environment, c.use_case_id, c.purpose, c.activity,
               coalesce(c.recorded_model_key, k.model_key, 'unknown') AS model_key,
               c.model_service, c.destination_model, c.api_type,
               coalesce(c.recorded_task, k.task,
                        CASE WHEN c.api_type LIKE '%embedding%' THEN 'embeddings' ELSE 'chat' END) AS task,
               c.prompt_name, c.prompt_version, c.run_id, c.trace_id, c.case_id,
               CASE WHEN c.status_code >= 400 THEN 'error' ELSE 'ok' END AS status,
               CASE WHEN c.status_code >= 400 THEN 1 ELSE 0 END AS is_error,
               c.status_code, c.error_category, c.latency_ms,
               c.input_tokens, c.output_tokens, c.input_tokens + c.output_tokens AS total_tokens,
               p.currency, p.price_source,
               p.input_usd_per_1m_tokens, p.output_usd_per_1m_tokens,
               c.input_tokens * p.input_usd_per_1m_tokens / 1e6 AS input_cost_usd,
               c.output_tokens * p.output_usd_per_1m_tokens / 1e6 AS output_cost_usd,
               (c.input_tokens * p.input_usd_per_1m_tokens
                + c.output_tokens * p.output_usd_per_1m_tokens) / 1e6 AS total_cost_usd,
               p.model_key IS NOT NULL AS priced,
               c.gateway_confirmed, c.app_recorded{agent_out}
        FROM calls c
        LEFT JOIN service_key k ON k.model_service = c.model_service
        LEFT JOIN {mkt}.v_model_price p
          ON p.model_key = coalesce(c.recorded_model_key, k.model_key)
         AND CAST(c.event_time AS DATE) >= p.effective_from
         AND (p.effective_to IS NULL OR CAST(c.event_time AS DATE) < p.effective_to)"""

V_MODEL_COST_DAILY = """CREATE OR REPLACE VIEW {obs}.v_model_cost_daily
        COMMENT 'Calls, errors, latency, tokens and cost per day, use case, activity, model and purpose' AS
        SELECT event_date, use_case_id, activity, model_key, model_service, purpose,
               count(*) AS calls, sum(is_error) AS errors,
               percentile_approx(latency_ms, 0.5) AS latency_p50_ms,
               percentile_approx(latency_ms, 0.95) AS latency_p95_ms,
               sum(input_tokens) AS input_tokens, sum(output_tokens) AS output_tokens,
               sum(input_cost_usd) AS input_cost_usd, sum(output_cost_usd) AS output_cost_usd,
               sum(total_cost_usd) AS total_cost_usd,
               sum(CASE WHEN priced THEN 0 ELSE 1 END) AS unpriced_calls
        FROM {obs}.v_model_call_cost
        GROUP BY event_date, use_case_id, activity, model_key, model_service, purpose"""

V_MODEL_USAGE_DAILY = """CREATE OR REPLACE VIEW {obs}.v_model_usage_daily
        COMMENT 'Calls, errors, latency and tokens per day, use case and model (gateway values preferred)' AS
        SELECT coalesce(i.event_date, g.event_date) AS event_date,
               coalesce(i.use_case_id, g.use_case_id, 'unattributed') AS use_case_id,
               coalesce(i.model_key, 'unknown') AS model_key,
               coalesce(i.model_service, g.model_service) AS model_service,
               coalesce(i.purpose, g.purpose) AS purpose,
               count(*) AS calls,
               sum(CASE WHEN coalesce(g.status_code, CASE WHEN i.status = 'ok' THEN 200 ELSE 500 END) >= 400
                        THEN 1 ELSE 0 END) AS errors,
               percentile_approx(coalesce(g.latency_ms, i.latency_ms), 0.5) AS latency_p50_ms,
               percentile_approx(coalesce(g.latency_ms, i.latency_ms), 0.95) AS latency_p95_ms,
               sum(coalesce(g.input_tokens, i.input_tokens)) AS input_tokens,
               sum(coalesce(g.output_tokens, i.output_tokens)) AS output_tokens,
               sum(CASE WHEN g.gateway_request_id IS NOT NULL THEN 1 ELSE 0 END) AS gateway_confirmed
        FROM {obs}.model_invocation i
        FULL OUTER JOIN {obs}.v_gateway_usage g ON g.event_id = i.event_id
        GROUP BY 1, 2, 3, 4, 5"""

WITH_AGENT = {"{agent_usage}": ", agent_id, prompt_name",
              "{prompt_name}": "coalesce(i.prompt_name, g.prompt_name) AS prompt_name",
              "{agent_call}": ",\n                   g.agent_id", "{agent_out}": ", c.agent_id"}
WITHOUT_AGENT = {"{agent_usage}": "", "{prompt_name}": "i.prompt_name", "{agent_call}": "", "{agent_out}": ""}


def _filled(sql: str, parts: dict[str, str]) -> str:
    for mark, text in parts.items():
        sql = sql.replace(mark, text)
    return sql


def upgrade() -> None:
    for column, comment in (("agent_id", "agent.agent_id (FK), from the key the gateway accepted"),
                            ("prompt_name", "prompt the caller reports (X-Nebula-Prompt)")):
        if not column_exists("obs", "gateway_usage", column):
            run_sql(f"ALTER TABLE {{obs}}.gateway_usage ADD COLUMNS ({column} STRING COMMENT '{comment}')")
    run_sql(_filled(V_GATEWAY_USAGE, WITH_AGENT), _filled(V_MODEL_CALL_COST, WITH_AGENT))


def downgrade() -> None:
    # Postgres drops no view another one reads, and keeps a view's columns on replace: drop all four, then rebuild
    run_sql("DROP VIEW IF EXISTS {obs}.v_model_usage_daily",
            "DROP VIEW IF EXISTS {obs}.v_model_cost_daily", "DROP VIEW IF EXISTS {obs}.v_model_call_cost",
            "DROP VIEW IF EXISTS {obs}.v_gateway_usage",
            "ALTER TABLE {obs}.gateway_usage DROP COLUMNS IF EXISTS (agent_id, prompt_name)",
            _filled(V_GATEWAY_USAGE, WITHOUT_AGENT), _filled(V_MODEL_CALL_COST, WITHOUT_AGENT), V_MODEL_COST_DAILY,
            V_MODEL_USAGE_DAILY)
