"""resource_share: prompts shared with people and organizations (ADR-043, item X-44)

Revision ID: 0033_resource_share
Revises: 0032_prompt_scorer_studio
Create Date: 2026-12-17

One row per share; ending a share sets ``revoked_at``, so who could see what, and when, stays on record. No row is
written here: until something is shared, a prompt is seen by its owner and by the roles that see every prompt.
"""
from lighthouse_poc.platform.migrations import run_sql

revision = "0033_resource_share"
down_revision = "0032_prompt_scorer_studio"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql(
        """CREATE TABLE IF NOT EXISTS {mkt}.resource_share (
        share_id STRING NOT NULL,
        resource_type STRING NOT NULL COMMENT 'prompt',
        resource_name STRING NOT NULL COMMENT 'org_resource.resource_name (FK)',
        org_id STRING NOT NULL COMMENT 'organization.org_id (FK): the organization of the resource when it was shared',
        grantee_type STRING NOT NULL COMMENT 'person or org',
        grantee_id STRING NOT NULL COMMENT 'principal.principal_id or organization.org_id (FK)',
        access STRING NOT NULL COMMENT 'view or edit',
        outside BOOLEAN NOT NULL COMMENT 'TRUE: with a person outside the organization (view only)',
        shared_by STRING NOT NULL COMMENT 'principal.principal_id (FK)',
        shared_at TIMESTAMP NOT NULL,
        revoked_at TIMESTAMP,
        revoked_by STRING COMMENT 'principal.principal_id (FK)',
        CONSTRAINT resource_share_pk PRIMARY KEY (share_id)
    ) COMMENT 'Who a prompt is shared with; a share that ended keeps its row (ADR-043)'
    TBLPROPERTIES ('delta.columnMapping.mode' = 'name')""")


def downgrade() -> None:
    run_sql("DROP TABLE IF EXISTS {mkt}.resource_share")
