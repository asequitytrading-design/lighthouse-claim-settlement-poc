"""prompt_release: the approved prompt each agent runs, and the one before it (ADR-038)

Revision ID: 0020_prompt_release
Revises: 0019_retire_scd2
Create Date: 2026-12-17

New table ``<mkt>.prompt_release`` (the "planned" table of the architecture page): per agent and prompt, slot
``current`` holds the published version the agent runs (its text, the model it was approved on and the release
decision behind it) and slot ``previous`` the version before it, handed over on publish
(``lighthouse_poc.platform.prompt_release``). Like ``agent`` and ``org_resource`` (revision 0019) it is SCD2: a
publish or a retirement adds a version of the row and closes the old one; nothing is deleted. The references
(``agent``, ``model_catalog``, ``release_decision``) are named in the column comments, not declared as constraints,
as in every other table here (the keys of ``agent`` and ``model_catalog`` carry ``valid_from``, so they cannot be
referenced on their own).

Data migration in the same revision: none. The rows are written on the next publish, or for every agent and its
published prompt by ``lighthouse platform releases sync`` (``scripts/setup_local.py`` runs it; on a workspace run it
once after this revision, see the deployment runbook).
"""
from lighthouse_poc.platform.migrations import run_sql

revision = "0020_prompt_release"
down_revision = "0019_retire_scd2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql(
        """CREATE TABLE IF NOT EXISTS {mkt}.prompt_release (
        agent_id STRING NOT NULL COMMENT 'agent.agent_id (FK): the application the prompt is released to',
        prompt_name STRING NOT NULL COMMENT 'Prompt registry name (catalog.schema.prompt)',
        slot STRING NOT NULL COMMENT 'current | previous',
        prompt_version STRING NOT NULL COMMENT 'The released version',
        template STRING NOT NULL COMMENT 'Its text, so the application can run it without the registry',
        model_key STRING COMMENT 'model_catalog.model_key (FK): the model it was approved on',
        release_decision_id STRING COMMENT 'release_decision.decision_id (FK): the approval behind it',
        published_at TIMESTAMP NOT NULL COMMENT 'When the version was published',
        created_by STRING NOT NULL, created_at TIMESTAMP NOT NULL, updated_at TIMESTAMP NOT NULL,
        is_active BOOLEAN NOT NULL COMMENT 'FALSE once the agent or the prompt is retired (ADR-037)',
        retired_at TIMESTAMP COMMENT 'When it was retired; NULL while active',
        retired_by STRING COMMENT 'Who retired it',
        valid_from TIMESTAMP NOT NULL COMMENT 'SCD2: this version of the row holds from',
        valid_to TIMESTAMP COMMENT 'SCD2: until (NULL = current)',
        is_current BOOLEAN NOT NULL COMMENT 'SCD2: the current version of the row',
        CONSTRAINT prompt_release_pk PRIMARY KEY (agent_id, prompt_name, slot, valid_from)
    ) COMMENT 'Prompts released to agents: the current and the previous published version (ADR-038)'
    TBLPROPERTIES ('delta.columnMapping.mode' = 'name')""")


def downgrade() -> None:
    run_sql("DROP TABLE IF EXISTS {mkt}.prompt_release")
