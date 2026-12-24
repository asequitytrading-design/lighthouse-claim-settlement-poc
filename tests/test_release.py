"""The one release decision the app and ``lighthouse promote`` share (X-91), offline."""

import contextlib
import io

import pytest

from lighthouse_poc import cli
from lighthouse_poc.approval import APPROVE, REJECT, ApprovalService
from lighthouse_poc.config import load_profile
from lighthouse_poc.exceptions import ConfigurationError, PromptRegistryError
from lighthouse_poc.prompt_service import PromptRegistryService
from lighthouse_poc.prompts import PromptResolver
from lighthouse_poc.release import ReleaseDecisionService
from lighthouse_poc.review import NEEDS_WORK
from tests.test_approval import BASE, LOGGER, NAME, CliRegistry, FakeClient, run, run_promote

WHY = "Reviewed judge rationales and failing cases."


def _service(client, evidence_run, steps):
    client.get_run = lambda run_id: evidence_run
    registry = CliRegistry(champion=1)
    return ReleaseDecisionService(
        ApprovalService(LOGGER, registry, client),
        lambda name, reference: PromptResolver(registry, name).resolve(reference),
        lambda: None,
        evidence=lambda record, run: steps.append(("evidence", dict(client.aliases))) or "how",
        written=lambda record: steps.append(("written", dict(client.aliases))),
    )


def test_commit_writes_then_records_the_evidence():
    client, steps = FakeClient(), []
    service = _service(client, run(), steps)
    assessment = service.assess("2", "run-2", APPROVE, name=NAME)
    proposal = service.prepare(assessment, "R", WHY, "champion", authorize=lambda prompt: {"org_id": "org-1"})
    assert assessment.allowed and not client.texts and proposal.record.org_id == "org-1"
    assert service.commit(proposal) == "how"
    assert steps == [("written", {"champion": 2}), ("evidence", {"champion": 2})]


def test_commit_refuses_what_the_evidence_does_not_support():
    client, steps = FakeClient(), []
    service = _service(client, run(verdict=NEEDS_WORK), steps)
    proposal = service.prepare(service.assess("2", "run-2", APPROVE, name=NAME), "R", WHY, "champion")
    with pytest.raises(ConfigurationError, match="does not support"):
        service.commit(proposal)
    assert not client.texts and not client.aliases and not steps


def test_a_rejection_moves_no_alias():
    client, steps = FakeClient(), []
    service = _service(client, run(), steps)
    proposal = service.prepare(service.assess("2", "run-2", REJECT, name=NAME), "R", WHY, "champion")
    service.commit(proposal)
    assert proposal.record.alias is None and not client.aliases


def test_an_unknown_decision_is_refused():
    with pytest.raises(ConfigurationError, match="decision must be"):
        _service(FakeClient(), run(), []).assess("2", "run-2", "maybe", name=NAME)


def test_the_app_and_the_command_line_write_the_same_record():
    code, _, cli_client = run_promote(["--prompt", "2", *BASE], run())
    app_client = FakeClient()
    app_client.get_run = lambda run_id: run()
    app = PromptRegistryService(
        load_profile("local", env={}),
        LOGGER,
        registry=CliRegistry(champion=1),
        client=app_client,
        recorder=lambda *a: {},
    )
    result = app.decide(NAME, "2", "run-2", APPROVE, BASE[3], BASE[5], True)
    assert code == 0 and result["recorded"] and result["published"]
    records = [next(iter(c.texts.values())) for c in (cli_client, app_client)]
    for record in records:
        for own in ("record_id", "decided_at", "recorded_by"):
            record.pop(own)
    assert records[0] == records[1] and cli_client.aliases == app_client.aliases == {"champion": 2}


def test_the_command_line_confirms_the_decision_before_recording_its_evidence(monkeypatch):
    """The alias has moved once written; a slow or failing evidence step must not hide the record ID."""

    def evidence_stops(*args):
        raise RuntimeError("stopped while recording the evidence")

    monkeypatch.setattr(cli, "_record_decision", evidence_stops)
    client, out = FakeClient(), io.StringIO()
    client.get_run = lambda run_id: run()
    ctx = cli.Context(load_profile("local", env={}), LOGGER, CliRegistry(champion=1), NAME, out, tracking_client=client)
    with contextlib.suppress(RuntimeError):
        cli.main(["promote", "--prompt", "2", *BASE], out=out, context_factory=lambda args, o: ctx)
    record_id = next(iter(client.texts.values()))["record_id"]
    assert client.aliases == {"champion": 2} and f"Recorded approved {record_id}" in out.getvalue()


# ------------------------------------------------------------------ a retired version stays out (X-79, ADR-037)
def _retired(client, version="2"):
    client.version_tags[(NAME, version, "lighthouse_retired")] = '{"by": "someone", "at": "t"}'
    return client


def test_a_retired_version_is_not_approved_even_when_the_loaded_prompt_does_not_show_it():
    """MLflow keeps a loaded version in its cache, so the tag is read from the registry, not from the prompt."""
    client, steps = _retired(FakeClient()), []
    service = _service(client, run(), steps)
    assessment = service.assess("2", "run-2", APPROVE, name=NAME)
    assert not assessment.prompt.tags and [c.name for c in assessment.checks if not c.passed] == ["not_retired"]
    with pytest.raises(ConfigurationError):
        service.commit(service.prepare(assessment, "R", WHY, "champion"))
    assert not client.texts and not client.aliases and not steps


def test_a_retired_version_can_still_be_rejected():
    client = _retired(FakeClient())
    service = _service(client, run(), [])
    service.commit(service.prepare(service.assess("2", "run-2", REJECT, name=NAME), "R", WHY, None))
    assert client.run_tags["lighthouse_approval_decision"] == REJECT and not client.aliases


def test_a_retired_version_is_not_published_again():
    client = _retired(FakeClient())
    client.version_tags[(NAME, "2", "lighthouse_approval_decision")] = APPROVE
    with pytest.raises(ConfigurationError, match="version 2 is retired, so it was not published. Choose a version"):
        ApprovalService(LOGGER, CliRegistry(champion=1), client).publish(NAME, "2")
    assert not client.aliases


def test_nothing_is_approved_when_whether_it_is_retired_cannot_be_read():
    client = FakeClient()

    def unreadable(name, version):
        raise RuntimeError("registry down")

    client.get_prompt_version = unreadable
    with pytest.raises(PromptRegistryError):
        _service(client, run(), []).assess("2", "run-2", APPROVE, name=NAME)
    assert not client.texts and not client.aliases


def test_the_command_line_refuses_a_retired_version(monkeypatch):
    original = FakeClient.__init__

    def retired_from_the_start(self, *args, **kwargs):
        original(self, *args, **kwargs)
        _retired(self)

    monkeypatch.setattr(FakeClient, "__init__", retired_from_the_start)
    code, out, client = run_promote(["--prompt", "2", *BASE], run())
    assert code == 1 and "FAIL  not_retired" in out and not client.texts and not client.aliases
