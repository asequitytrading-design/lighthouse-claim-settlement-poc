"""agent: the Scorer Studio is shown as Prompt Scorer Studio (item X-43)

Revision ID: 0032_prompt_scorer_studio
Revises: 0030_gateway_connection
Create Date: 2026-12-17

Data only: the display name of the agent ``studio_scorers`` and the first words of its description. The agent's ID, its
key and its history stay. A name or a description someone chose is kept. (0031 is reserved for item AG5.)
"""
from lighthouse_poc.platform.migrations import run_sql

revision = "0032_prompt_scorer_studio"
down_revision = "0030_gateway_connection"
branch_labels = None
depends_on = None

OLD, NEW = ("Scorer Studio", "Writes a scorer ("), ("Prompt Scorer Studio", "Writes a prompt scorer (")


def _rename(old: tuple[str, str], new: tuple[str, str]) -> None:
    where = "WHERE agent_id = 'studio_scorers' AND is_current"
    run_sql(f"UPDATE {{mkt}}.agent SET display_name = '{new[0]}' {where} AND display_name = '{old[0]}'")
    run_sql(f"UPDATE {{mkt}}.agent SET description = REPLACE(description, '{old[1]}', '{new[1]}') {where} "
            f"AND description LIKE '{old[1]}%'")


def upgrade() -> None:
    _rename(OLD, NEW)


def downgrade() -> None:
    _rename(NEW, OLD)
