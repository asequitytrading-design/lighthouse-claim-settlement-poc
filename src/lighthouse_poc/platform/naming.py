"""Unity Catalog names of the AI Marketplace data platform.

Four schemas per environment, all in one catalog:
  <prefix>ai_marketplace    governed reference data: model catalog, use cases, release decisions,
                            migration history and restore points
  <prefix>ai_observability  usage and quality events: model invocations, evaluations, vector
                            queries, and views joined with system.ai_gateway.usage
  <prefix>ai_knowledge      knowledge base: documents, embedded chunks, vector index
  <prefix>ai_claims         synthetic claims data the agents read (stand-in for the client's
                            claims lakehouse) and the agent tool functions (managed MCP)
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from ..exceptions import ConfigurationError

_IDENTIFIER = re.compile(r"^[a-z][a-z0-9_]*$")
_PREFIX = re.compile(r"^([a-z][a-z0-9_]*_)?$")


def dev_prefix(user_name: str) -> str:
    """Personal schema prefix from a user name or e-mail: 'a.b-c@example.com' -> 'dev_a_b_c_'."""
    local = user_name.split("@", 1)[0].lower()
    slug = re.sub(r"[^a-z0-9]+", "_", local).strip("_") or "user"
    return f"dev_{slug}_"


@dataclass(frozen=True)
class PlatformNames:
    catalog: str
    prefix: str = ""

    def __post_init__(self):
        if not _IDENTIFIER.match(self.catalog):
            raise ConfigurationError(f"Invalid catalog name {self.catalog!r}")
        if not _PREFIX.match(self.prefix):
            raise ConfigurationError(
                f"Invalid schema prefix {self.prefix!r}: lowercase letters, digits and _ ending in _"
            )

    # schemas (unqualified, as Alembic and information_schema use them)
    @property
    def marketplace(self) -> str:
        return f"{self.prefix}ai_marketplace"

    @property
    def observability(self) -> str:
        return f"{self.prefix}ai_observability"

    @property
    def knowledge(self) -> str:
        return f"{self.prefix}ai_knowledge"

    @property
    def claims(self) -> str:
        return f"{self.prefix}ai_claims"

    @property
    def schemas(self) -> tuple[str, ...]:
        return (self.marketplace, self.observability, self.knowledge, self.claims)

    def fq(self, schema: str, table: str) -> str:
        """Fully qualified name: catalog.schema.table."""
        return f"{self.catalog}.{schema}.{table}"

    def table(self, name: str) -> str:
        """Fully qualified name of a platform table by its short name."""
        try:
            return self.fq(TABLE_SCHEMAS[name](self), name)
        except KeyError:
            raise ConfigurationError(f"Unknown platform table {name!r}") from None

    def sql_names(self, qualified: bool = True) -> dict[str, str]:
        """Placeholders for migration SQL: {catalog}, {mkt}, {obs}, {kn}, {clm}.

        ``qualified`` (Unity Catalog): catalog.schema. Unqualified for targets where the catalog is
        the connection's database (Postgres: CREATE SCHEMA takes no database name)."""
        q = f"{self.catalog}." if qualified else ""
        return {
            "catalog": self.catalog,
            "mkt": f"{q}{self.marketplace}",
            "obs": f"{q}{self.observability}",
            "kn": f"{q}{self.knowledge}",
            "clm": f"{q}{self.claims}",
        }

    @property
    def vector_index(self) -> str:
        return self.fq(self.knowledge, "document_chunk_index")


TABLE_SCHEMAS = {
    "model_catalog": lambda n: n.marketplace,
    "use_case": lambda n: n.marketplace,
    "release_decision": lambda n: n.marketplace,
    "schema_migration_audit": lambda n: n.marketplace,
    "model_price": lambda n: n.marketplace,
    "model_invocation": lambda n: n.observability,
    "eval_run": lambda n: n.observability,
    "eval_case_result": lambda n: n.observability,
    "vector_query": lambda n: n.observability,
    "gateway_usage": lambda n: n.observability,
    "source_document": lambda n: n.knowledge,
    "document_chunk": lambda n: n.knowledge,
    "app_config": lambda n: n.marketplace,
    "eval_dataset_change": lambda n: n.marketplace,
    "eval_dataset_snapshot": lambda n: n.marketplace,
    "agent": lambda n: n.marketplace,
    "agent_version": lambda n: n.marketplace,
    "agent_tool": lambda n: n.marketplace,
    "organization": lambda n: n.marketplace,  # access control (0010, ADR-028)
    "principal": lambda n: n.marketplace,
    "principal_identity": lambda n: n.marketplace,
    "role_binding": lambda n: n.marketplace,
    "idp_group_mapping": lambda n: n.marketplace,
    "org_resource": lambda n: n.marketplace,
    "auth_session": lambda n: n.marketplace,
    "access_audit": lambda n: n.marketplace,
    "resource_share": lambda n: n.marketplace,  # prompts shared with people (0033, ADR-043)
    "scorer": lambda n: n.marketplace,  # scorer files: references (0013, ADR-030)
    "scorer_version": lambda n: n.marketplace,
    "eval_config": lambda n: n.marketplace,  # evaluation configurations (0015, ADR-030)
    "prompt_release": lambda n: n.marketplace,  # prompts released to agents (0020, ADR-038)
    "gateway_agent": lambda n: n.marketplace,  # agents in the AI gateway (0022, ADR-039)
    "gateway_model": lambda n: n.marketplace,  # the model behind each gateway alias (0024, ADR-039)
    "gateway_connection": lambda n: n.marketplace,  # the Kong connection given in the app (0030, ADR-042)
    "job_limit": lambda n: n.marketplace,  # background-job limits set in the app (0037, ADR-051)
    "model_notice": lambda n: n.marketplace,  # lifecycle notices of models (0038, MM1)
    "model_register": lambda n: n.marketplace,  # which models may be used (0039, MM8)
    "model_decision": lambda n: n.marketplace,  # decisions on register entries, written once (0039, MM8)
    "model_upgrade": lambda n: n.marketplace,  # one organization replaces one model (0041, MM3)
    "model_upgrade_item": lambda n: n.marketplace,  # one prompt of an upgrade (0041, MM3)
    "model_parameter": lambda n: n.marketplace,  # what a model is measured against, versioned (0040, MM10)
    "model_assessment": lambda n: n.marketplace,  # one assessment of a model (0040, MM10)
    "model_assessment_result": lambda n: n.marketplace,  # one row per parameter and model (0040, MM10)
    "claim_case": lambda n: n.claims,
    "claim_document": lambda n: n.claims,
}
