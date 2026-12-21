"""prompt_release (revision 0020, ADR-038): which agents get which release, and failures never undo the action."""

import logging
from dataclasses import replace

from lighthouse_poc.platform.agent_registry import DEFAULT_AGENT
from lighthouse_poc.platform.dialect import DatabricksDialect, PostgresDialect
from lighthouse_poc.platform.prompt_release import PromptReleases, PromptReleaseWriter, Release, plan_releases

LOG = logging.getLogger("test")
PUBLISHED = {
    "version": "3",
    "status": "published",
    "template": "Hi {{case}}",
    "review": {"run_id": "r-3", "record_id": "d-3", "published_at": "2026-12-17T10:00:00+00:00"},
}
VERSIONS = {
    "lh.claim_settlement_review": [PUBLISHED, {"version": "2", "status": "retired", "template": "old"}],
    "lh.doc_check": [{"version": "1", "status": "pending review", "template": "x"}],
}
qualify = lambda short: f"lh.{short}"
OTHER = replace(DEFAULT_AGENT, agent_id="agt_doc", version=replace(DEFAULT_AGENT.version, prompt_name="doc_check"))
RETIRED = replace(DEFAULT_AGENT, agent_id="agt_gone", status="retired")


def test_only_agents_that_run_a_published_prompt_and_are_not_retired_get_a_release():
    planned = plan_releases(
        [DEFAULT_AGENT, OTHER, RETIRED],
        qualify,
        VERSIONS.__getitem__,
        model_of_run=lambda prompt, run: "qwen35-122b" if run == "r-3" else None,
    )
    assert planned == [
        Release(
            "claims_copilot",
            "lh.claim_settlement_review",
            "3",
            "Hi {{case}}",
            "qwen35-122b",
            "d-3",
            planned[0].published_at,
        )
    ]
    assert planned[0].published_at.isoformat().startswith("2026-12-17T10:00")


def test_release_sql_hands_over_current_to_previous_on_both_dialects():
    for dialect in (DatabricksDialect(), PostgresDialect()):
        writer = PromptReleaseWriter("c.mkt.prompt_release", dialect, decisions="c.mkt.release_decision")
        sql = writer.release(plan_releases([DEFAULT_AGENT], qualify, VERSIONS.__getitem__)[0], "p-dev")
        previous, _, current, _ = sql
        assert "'previous'" in previous and "slot = 'current'" in previous and "prompt_version <> '3'" in previous
        assert (
            "WHERE NOT EXISTS" in current
            and "COALESCE((SELECT MAX(d.model_key) FROM c.mkt.release_decision d" in current
        )
        assert all(s.startswith(("INSERT", "UPDATE")) for s in sql)  # nothing is ever deleted
        assert "agent_id = 'claims_copilot'" in writer.retire("p", agent_id="claims_copilot")[0]


def test_publishing_releases_to_the_agents_of_that_prompt_and_failures_are_reported_not_raised():
    written = []
    releases = PromptReleases(
        lambda: PromptReleaseWriter("t", PostgresDialect()),
        written.append,
        lambda: [DEFAULT_AGENT, OTHER, RETIRED],
        qualify,
        VERSIONS.__getitem__,
        LOG,
    )
    assert releases.published("lh.claim_settlement_review", "p-dev") == "written" and len(written[0]) == 4
    assert releases.published("lh.doc_check", "p-dev") == "skipped"  # nothing published: no release
    assert releases.sync() == ("written", 1)

    def down(statements):
        raise RuntimeError("TABLE_OR_VIEW_NOT_FOUND prompt_release")

    broken = PromptReleases(
        lambda: PromptReleaseWriter("t", PostgresDialect()),
        down,
        lambda: [DEFAULT_AGENT],
        qualify,
        VERSIONS.__getitem__,
        LOG,
    )
    assert broken.agent_retired("claims_copilot", "p") == "failed"  # logged; the retirement stands
