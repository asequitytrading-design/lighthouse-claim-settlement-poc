"""Model names without the ``claims-`` prefix: small, medium, judge, judge-alt, alt-qwen-next, alt-llama (X-22)

Revision ID: 0017_model_names
Revises: 0016_agent_marketplace
Create Date: 2026-12-16

Data only. The platform serves any use case, so its logical model names do not name one. Every stored name
follows, or prices, costs and quality views would not find the earlier rows any more: model catalog and rate
card (their history stays, no new version), calls, evaluation runs, decisions, agents and the default model of
the app. Which model ran, its tokens and its scores do not change. MLflow runs keep the name they were logged with.

Only the six names are touched, so a re-run changes nothing.
"""
from lighthouse_poc.platform.migrations import run_sql

revision = "0017_model_names"
down_revision = "0016_agent_marketplace"
branch_labels = None
depends_on = None

PREFIX = "claims-"
NAMES = ("small", "medium", "judge", "judge-alt", "alt-qwen-next", "alt-llama")
COLUMNS = (("{mkt}.model_catalog", "model_key"), ("{mkt}.model_price", "model_key"),
           ("{mkt}.agent_version", "model_key"), ("{mkt}.agent_version", "judge_model_key"),
           ("{mkt}.release_decision", "model_key"), ("{obs}.eval_run", "model_key"), ("{obs}.eval_run", "judge_model_key"),
           ("{obs}.model_invocation", "model_key"), ("{obs}.gateway_usage", "model_key"))
APP_DEFAULT = "{mkt}.app_config"


def _listed(names) -> str:
    return ", ".join(f"'{n}'" for n in names)


def upgrade() -> None:
    old = _listed(PREFIX + n for n in NAMES)
    run_sql(*[f"UPDATE {table} SET {column} = SUBSTRING({column}, {len(PREFIX) + 1}) WHERE {column} IN ({old})"
              for table, column in COLUMNS],
            f"UPDATE {APP_DEFAULT} SET config_value = SUBSTRING(config_value, {len(PREFIX) + 1}) "
            f"WHERE config_key = 'default_model' AND config_value IN ({old})",
            f"UPDATE {{mkt}}.model_catalog SET notes = REPLACE(notes, '{PREFIX}', '') WHERE notes LIKE '%{PREFIX}%'")


def downgrade() -> None:
    new = _listed(NAMES)
    run_sql(*[f"UPDATE {table} SET {column} = CONCAT('{PREFIX}', {column}) WHERE {column} IN ({new})"
              for table, column in COLUMNS],
            f"UPDATE {APP_DEFAULT} SET config_value = CONCAT('{PREFIX}', config_value) "
            f"WHERE config_key = 'default_model' AND config_value IN ({new})")
