"""X-95: evaluation adapters are a port with a registry: a new one is a class and a registration, no branch to add."""

from __future__ import annotations

import logging

import pytest
import yaml

from lighthouse_poc import eval_adapters
from lighthouse_poc.exceptions import ConfigurationError
from lighthouse_poc.prompt_eval import build_runner, check_variables
from lighthouse_poc.rubric import SPEC_DIR, load_spec


class Echo(eval_adapters.EvalAdapter):
    name = "echo"

    def runner(self, spec, prompt, model, logger, registry):
        return lambda inputs: {"echo": inputs}


@pytest.fixture
def echo(monkeypatch, tmp_path):
    monkeypatch.setitem(eval_adapters.ADAPTERS, "echo", Echo())
    raw = yaml.safe_load((SPEC_DIR / "claim_intake_triage.yaml").read_text(encoding="utf-8"))
    path = tmp_path / "echo.yaml"
    path.write_text(yaml.safe_dump({**raw, "adapter": "echo"}), encoding="utf-8")
    return path


def test_a_registered_adapter_is_accepted_by_a_spec_and_runs_the_records(echo):
    spec = load_spec(echo)
    run = build_runner(spec, None, None, logging.getLogger("t"), None)
    assert run({"a": 1}) == {"echo": {"a": 1}}
    check_variables(spec, None, [{"inputs": {}}])  # an adapter that needs no variables checks none


def test_an_unregistered_adapter_is_refused_with_the_registered_names(echo, monkeypatch):
    monkeypatch.delitem(eval_adapters.ADAPTERS, "echo")
    with pytest.raises(ConfigurationError, match="chat_prompt.*claim_settlement"):
        load_spec(echo)


def test_the_two_shipped_adapters_are_registered_under_their_own_names():
    assert {name: adapter.name for name, adapter in eval_adapters.ADAPTERS.items()} == {
        "chat_prompt": "chat_prompt",
        "claim_settlement": "claim_settlement",
    }
    assert eval_adapters.adapter_for("claim_settlement").claim_contract
    assert not eval_adapters.adapter_for("chat_prompt").claim_contract
