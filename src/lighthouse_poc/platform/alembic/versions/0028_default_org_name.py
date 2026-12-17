"""organization: the default organization is shown as Platform Team (item X-39)

Revision ID: 0028_default_org_name
Revises: 0027_model_alias
Create Date: 2026-12-17

Data only: the display name of the organization ``agenticplatform``, and the owning team of the agents that carry that
name. The ID and slug stay, so nothing that belongs to the organization moves. A name someone chose is kept.
"""
from lighthouse_poc.platform.migrations import run_sql

revision = "0028_default_org_name"
down_revision = "0027_model_alias"
branch_labels = None
depends_on = None

OLD, NEW = "AgenticPlatform", "Platform Team"


def _rename(old: str, new: str) -> None:
    run_sql(f"UPDATE {{mkt}}.organization SET name = '{new}' WHERE org_id = 'agenticplatform' AND name = '{old}'")
    run_sql(f"UPDATE {{mkt}}.agent SET owner_team = '{new}' WHERE owner_team = '{old}' AND is_current "
            "AND COALESCE(org_id, 'agenticplatform') = 'agenticplatform'")


def upgrade() -> None:
    _rename(OLD, NEW)


def downgrade() -> None:
    _rename(NEW, OLD)
