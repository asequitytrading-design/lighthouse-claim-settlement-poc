"""Kong's call log -> gateway_usage (B3): who called, what is never stored, restarts, rotation."""

import json
import logging
from types import SimpleNamespace

import pytest

from lighthouse_poc.exceptions import ConfigurationError
from lighthouse_poc.platform.kong_usage import KongLogUsage, LogFile, row_of
from lighthouse_poc.platform.naming import PlatformNames
from lighthouse_poc.platform.usage_source import usage_source_for

LOG, NAMES = logging.getLogger("test-kong-usage"), PlatformNames("lighthouse", "")
AGENT_TAGS = ["managed-by:nebula", "nebula-env:local", "agent:claims_copilot", "org:agenticplatform"]


def call(n=1, tags=AGENT_TAGS, headers=None, status=200, username="nebula:local:claims_copilot", **kw):
    """A line as Kong 3.9.3 writes it (shortened)."""
    return {
        "started_at": 1797421261246 + n,
        "request": {"id": f"req-{n}", "uri": "/ai/small/chat/completions", "headers": headers or {}},
        "route": {"name": "small"},
        "consumer": {"username": username, "tags": tags} if username else None,
        "response": {"status": status},
        "latencies": {"request": 719, "proxy": 706, "kong": 6},
        "ai": {
            "proxy": {
                "usage": {"prompt_tokens": 301, "completion_tokens": 37, "total_tokens": 338},
                "meta": {"response_model": "qwen"},
            }
        },
        **kw,
    }


def test_an_agents_call_is_attributed_by_its_key_not_by_what_it_says():
    row = row_of(
        call(
            headers={
                "x-nebula-prompt": "intake-triage@3",
                "x-lighthouse-org": "someone-else",
                "x-lighthouse-tags": '{"lh_org": "someone-else", "lh_event_id": "stolen"}',
            }
        )
    )
    assert (row["agent_id"], row["org_id"], row["event_id"], row["environment"]) == (
        "claims_copilot",
        "agenticplatform",
        None,
        "local",
    )
    assert (row["prompt_name"], row["prompt_version"], row["model_key"]) == ("intake-triage", "3", "small")
    assert (row["input_tokens"], row["output_tokens"], row["latency_ms"], row["status_code"]) == (301, 37, 719, 200)


def test_the_platforms_own_call_keeps_its_tags():
    row = row_of(
        call(
            tags=["lighthouse"],
            username="lighthouse-local-dev",
            headers={
                "x-lighthouse-tags": json.dumps(
                    {
                        "lh_event_id": "e1",
                        "lh_use_case": "u",
                        "lh_org": "o",
                        "lh_model_key": "judge-alt",
                        "lh_prompt_version": "4",
                        "lh_activity": "eval",
                    }
                )
            },
        )
    )
    assert (
        row["event_id"],
        row["use_case_id"],
        row["org_id"],
        row["model_key"],
        row["prompt_version"],
        row["activity"],
        row["agent_id"],
    ) == ("e1", "u", "o", "judge-alt", "4", "eval", None)


@pytest.mark.parametrize("line", [call(username=None, status=401), {"request": {"id": "x"}}, {}, call(route=None)])
def test_calls_without_a_known_caller_are_left_out(line):
    assert row_of(line) is None


@pytest.mark.parametrize("value", ["no version", "a@b@c", "x" * 400 + "@1", "{{x}}@1", None, 5, ["p@1", "q@2"]])
def test_a_strange_prompt_header_never_breaks_a_row(value):
    row = row_of(call(headers={"x-nebula-prompt": value, "x-lighthouse-tags": "not json"}))
    assert row["prompt_name"] == ("p" if isinstance(value, list) else None)


def test_the_log_is_read_once_and_from_the_start_after_a_rotation(tmp_path):
    path = tmp_path / "calls.jsonl"
    path.write_bytes(b"one\ntwo\nunfin")
    log = LogFile(path)
    assert log.read() == [b"one", b"two", b""] == log.read()  # not stored yet: read again
    log.done()
    assert log.read() == []
    with path.open("ab") as f:
        f.write(b"ished\n")
    assert log.read()[0] == b"unfinished"
    log.done()
    path.write_bytes(b"new\n")
    assert log.read()[0] == b"new"


def test_the_profile_chooses_the_log_and_a_missing_file_is_skipped(tmp_path):
    platform = SimpleNamespace(usage_source="kong_log", usage_log=str(tmp_path / "none.jsonl"), dialect="postgres")
    source = usage_source_for(SimpleNamespace(platform=platform), NAMES, LOG)
    assert isinstance(source, KongLogUsage) and source.sync(None).status == "skipped"
    platform.usage_log = None
    with pytest.raises(ConfigurationError, match="usage_log"):
        usage_source_for(SimpleNamespace(platform=platform), NAMES, LOG)


def test_both_dialects_build_one_insert_without_secrets():
    row = row_of(call(headers={"apikey": "neb_secret", "x-nebula-prompt": "p@1"}))
    for dialect in ("postgres", "databricks"):
        sql = KongLogUsage(NAMES, LOG, 48, "x", dialect).insert_sql([row])
        assert "NOT EXISTS" in sql and "neb_secret" not in sql and "CAST(s.input_tokens AS BIGINT)" in sql
