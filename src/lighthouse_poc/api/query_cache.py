"""Which cached reads a write may change: cache domains (item PF3, ``docs/spec-performance.md``).

``AppServices`` keeps recent warehouse reads for a short time (dashboards, run lists, the agent registry). Until PF3 any
write emptied all of them, including the writes the signed-in person causes by merely using the app (a session's
last-seen time, an audit row), so a warm page went cold on every request.

A statement now names the tables it reads or writes, and every table belongs to a *domain* (``usage``, ``evaluations``,
``prompts``, ``agents``, ``access``, ...). A cached read carries the domains of the tables it reads; a write drops the
cached reads of the domains of the tables it writes and nothing else.

Unknown is never "nothing": a table that is not listed below, a statement from which no table can be read, or a
read that names one, gets no domain, and then every write drops it and it drops with every write (the old behaviour for
that statement). So a table added later is safe before it is listed; listing it makes it precise.

The access store has its own writer (``AppServices.access_sql``, which ``create_app`` gives ``AccessRuntime``) that only
drops the ``access`` domain: sessions, people, bindings, organizations, resource ownership, shares and the audit never hold
anything the feature reads cache. The features' own stores (evaluation configurations, datasets, use cases, scorers) use
``AppServices.platform_sql``, whose writes drop the domains of the tables they write.
"""

from __future__ import annotations

import re
import threading
from collections import Counter
from typing import Iterable

ACCESS = "access"
_DOMAINS: dict[str, tuple[str, ...]] = {
    ACCESS: (
        "access_audit auth_session idp_group_mapping org_resource organization principal principal_identity "
        "resource_share role_binding"
    ).split(),
    "agents": "agent agent_tool agent_version gateway_agent gateway_connection gateway_model".split(),
    "evaluations": "eval_config eval_run eval_case_result release_decision v_eval_trend".split(),
    "datasets": "eval_dataset_change eval_dataset_snapshot".split(),
    "scorers": "scorer scorer_version".split(),
    "prompts": ["prompt_release"],
    "jobs": ["job_limit"],  # limits set in the app (X-68)
    "usage": "gateway_usage model_invocation vector_query v_gateway_usage".split(),
    "models": (
        "model_catalog model_notice model_register model_decision model_parameter model_assessment model_assessment_result model_upgrade model_upgrade_item model_price model_alias v_model_catalog_current v_model_price"
    ).split(),
    "settings": ["app_config"],
    "usecases": ["use_case"],
    "data": "claim_case claim_document document_chunk source_document".split(),
    "system": "alembic_version schema_migration_audit".split(),
}
# views over tables of more than one domain: a change in any of them changes the view
_VIEWS: dict[str, tuple[str, ...]] = {
    "v_model_call_cost": ("usage", "models"),
    "v_model_cost_daily": ("usage", "models"),
    "v_model_usage_daily": ("usage", "models"),
}
TABLE_DOMAINS: dict[str, frozenset[str]] = {
    **{table: frozenset({domain}) for domain, tables in _DOMAINS.items() for table in tables},
    **{view: frozenset(domains) for view, domains in _VIEWS.items()},
}

_NAME = r"([`\"\w.]+)"
# a name after FROM, JOIN or USING that is followed by "(" is a function, not a table; after INTO, UPDATE and TABLE it is the
# table (INSERT INTO t (a, b))
_READ = re.compile(rf"\b(?:from|join|using)\s+{_NAME}(?![`\"\w.]|\s*\()", re.IGNORECASE)
_WRITE = re.compile(rf"\b(?:into|update|truncate\s+table|table)\s+{_NAME}", re.IGNORECASE)
_CTE = re.compile(r"(?:\bwith|,)\s+(\w+)\s+as\s*\(", re.IGNORECASE)
_COMMA_JOIN = re.compile(r"\bfrom\s+[^\s,()]+(?:\s+(?:as\s+)?\w+)?\s*,", re.IGNORECASE)
_NOT_TABLES = {"select", "lateral", "only", "values", "unnest", "if", "exists", "not"}


def tables_of(sql: str) -> set[str] | None:
    """The tables (last name, lower case) a statement reads or writes; None when it names none, or names them in a
    form this does not read (``FROM a, b``): unknown."""
    if _COMMA_JOIN.search(sql):
        return None
    ctes = {name.lower() for name in _CTE.findall(sql)}
    found = set()
    for raw in [*_READ.findall(sql), *_WRITE.findall(sql)]:
        name = raw.replace("`", "").replace('"', "").split(".")[-1].lower()
        if name and name not in _NOT_TABLES and name not in ctes:
            found.add(name)
    return found or None


def domains_of(sql: str) -> frozenset[str] | None:
    """The domains of a statement, or None when any table it names has no domain or it names none (unknown)."""
    tables = tables_of(sql)
    if not tables:
        return None
    found: set[str] = set()
    for table in tables:
        domains = TABLE_DOMAINS.get(table)
        if domains is None:
            return None
        found |= domains
    return frozenset(found)


def reason_of(domains: Iterable[str] | None, cause: str = "write") -> str:
    """``write:usage`` / ``write:prompts+usage`` / ``write:unknown``: why entries were dropped, for the counters."""
    return f"{cause}:{'+'.join(sorted(domains))}" if domains else f"{cause}:unknown"


class CacheCounters:
    """Hits, misses and evictions (with the reason) of the query cache since the process started."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.hits = self.misses = 0
        self.evictions: Counter[str] = Counter()

    def hit(self) -> None:
        with self._lock:
            self.hits += 1

    def miss(self) -> None:
        with self._lock:
            self.misses += 1

    def evicted(self, reason: str, count: int) -> None:
        if count:
            with self._lock:
                self.evictions[reason] += count

    def snapshot(self, entries: int) -> dict:
        with self._lock:
            return {
                "entries": entries,
                "hits": self.hits,
                "misses": self.misses,
                "evictions": dict(sorted(self.evictions.items())),
                "evicted": sum(self.evictions.values()),
            }
