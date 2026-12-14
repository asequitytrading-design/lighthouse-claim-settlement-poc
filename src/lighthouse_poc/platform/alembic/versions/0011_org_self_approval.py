"""Organization setting: may authors approve their own prompt versions (ADR-029, AC13)

Revision ID: 0011_org_self_approval
Revises: 0010_access_control
Create Date: 2026-12-14

New column ``<mkt>.organization.self_approval`` ('allowed' | 'blocked'). With 'allowed' the author of a
prompt version may approve and publish it and the decision is recorded as self-approved (version tag
``lighthouse.review.self_approved``; on ``release_decision`` author = reviewer). With 'blocked' the
separation-of-duties rule of ADR-028 applies as before. Org admins and superadmins change it on the
Access & roles page (audited).

Data migration in the same revision: every existing organization gets 'allowed' (the Lead's decision,
2026-12-14), filling NULLs only, so a re-run keeps a value an admin has set.
"""
from lighthouse_poc.platform.migrations import column_exists, run_sql

revision = "0011_org_self_approval"
down_revision = "0010_access_control"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if not column_exists("mkt", "organization", "self_approval"):
        run_sql("ALTER TABLE {mkt}.organization ADD COLUMNS ("
                "self_approval STRING COMMENT 'allowed | blocked: may authors approve their own versions (ADR-029)')")
    run_sql("UPDATE {mkt}.organization SET self_approval = 'allowed' WHERE self_approval IS NULL")


def downgrade() -> None:
    run_sql("ALTER TABLE {mkt}.organization DROP COLUMNS IF EXISTS (self_approval)")
