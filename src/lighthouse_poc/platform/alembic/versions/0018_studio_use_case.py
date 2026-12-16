"""The studio's two agents belong to one use case, ``use_case_studio`` (X-25, ADR-033)

Revision ID: 0018_studio_use_case
Revises: 0017_model_names
Create Date: 2026-12-16

Data only. A use case can have several prompts; the studio's two are the first example. Each agent was registered
with the name of its own evaluation spec as its use case. Only a row that still has that name changes, so a
use case that somebody chose in the app stays. Calls, runs and decisions keep what they were recorded with.
"""
from lighthouse_poc.platform.migrations import run_sql

revision = "0018_studio_use_case"
down_revision = "0017_model_names"
branch_labels = None
depends_on = None

AGENTS = (("studio_scorers", "studio_scorer_draft"), ("studio_records", "studio_dataset_draft"))
USE_CASE = "use_case_studio"


def upgrade() -> None:
    run_sql(*[f"UPDATE {{mkt}}.agent SET use_case_id = '{USE_CASE}' WHERE agent_id = '{agent}' AND use_case_id = '{spec}'"
              for agent, spec in AGENTS])


def downgrade() -> None:
    run_sql(*[f"UPDATE {{mkt}}.agent SET use_case_id = '{spec}' WHERE agent_id = '{agent}' AND use_case_id = '{USE_CASE}'"
              for agent, spec in AGENTS])
