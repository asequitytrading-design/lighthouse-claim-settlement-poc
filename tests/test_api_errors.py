"""User-facing error catalogue: every failure becomes a polite, factual notice with a reference."""

import asyncio
import json
import logging

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from lighthouse_poc.api.chat_routes import _sse
from lighthouse_poc.api.errors import CATALOG, FALLBACK, RULES, install_error_handlers
from lighthouse_poc.exceptions import ConfigurationError, ModelInvocationError, PromptRegistryError
from lighthouse_poc.platform.access_sql import AccessStoreNotGranted, AccessStoreUnavailable
from lighthouse_poc.platform.migrations import MigrationError


class OperationalError(Exception):
    """Stands in for sqlalchemy.exc.OperationalError (matched by text, not type)."""


DAILY = (
    "(databricks.sql.exc.RequestError) Error during request to server: BAD_REQUEST: Sorry, cannot "
    "run the resource because you have hit your free daily limit. Please come back again tomorrow."
)


@pytest.mark.parametrize(
    "exc, code, status",
    [
        (OperationalError(DAILY), "daily_compute_limit", 503),
        (ModelInvocationError("Too Many Requests", category="rate_limit"), "rate_limited", 429),
        (RuntimeError("HTTP 429 from gateway"), "rate_limited", 429),
        (RuntimeError("SQL warehouse abc is STOPPED"), "warehouse_unavailable", 503),
        (
            RuntimeError("psycopg.OperationalError: connection to server at host failed"),
            "session_store_unavailable",
            503,
        ),
        # access.store ops: the database of people and sessions is down; it is not a conversation-storage outage
        (AccessStoreUnavailable("cannot be reached"), "access_store_unavailable", 503),
        (AccessStoreNotGranted("no grant"), "access_store_not_granted", 503),
        (ModelInvocationError("bad token", category="auth"), "signed_out", 401),
        (RuntimeError("PERMISSION_DENIED: User does not have SELECT on table x"), "permission_denied", 403),
        (
            RuntimeError("[TABLE_OR_VIEW_NOT_FOUND] The table or view `w`.`s`.`t` cannot be found"),
            "setup_incomplete",
            503,
        ),
        (MigrationError("schema behind head"), "setup_incomplete", 503),
        # Postgres schema behind head (a pull without `platform db upgrade`): not a conversation-storage outage
        (
            RuntimeError(
                '(psycopg.errors.UndefinedTable) relation "lighthouse.ai_marketplace.organization" does not exist'
            ),
            "setup_incomplete",
            503,
        ),
        (
            RuntimeError('(psycopg.errors.UndefinedColumn) column "self_approval" does not exist'),
            "setup_incomplete",
            503,
        ),
        (PromptRegistryError("alias not set"), "not_published", 409),
        (PromptRegistryError("mlflow said no"), "prompt_registry", 502),
        (ModelInvocationError("endpoint gone", category="not_found"), "model_unavailable", 502),
        (TimeoutError("read"), "timed_out", 504),
        (ConnectionError("refused"), "service_unreachable", 503),
        (ConfigurationError("LIGHTHOUSE_X unset"), "configuration", 500),
        (KeyError("boom"), "unexpected", 500),
    ],
)
def test_catalogue_maps_failures_to_notices(exc, code, status):
    err = CATALOG.classify(exc)
    assert (err.code, err.status) == (code, status)
    assert err.title and err.message and err.action and len(err.reference) == 8


def test_cause_chain_is_searched_and_status_numbers_alone_do_not_match():
    try:
        try:
            raise OperationalError(DAILY)
        except OperationalError as inner:
            raise RuntimeError("query failed") from inner
    except RuntimeError as outer:
        assert CATALOG.classify(outer).code == "daily_compute_limit"
    assert CATALOG.classify(RuntimeError("run 401 took 429 ms")).code == "unexpected"


def test_every_notice_is_polite_and_never_blames_the_user():
    for rule in (*RULES, FALLBACK):
        text = f"{rule.title} {rule.message} {rule.action}"
        assert "please" in rule.action.lower() or rule.action.startswith("Please"), rule.code
        assert not any(w in text.lower() for w in ("you did", "your fault", "invalid input", "stupid"))
        assert "Traceback" not in text and "Exception" not in text


def _app():
    app = FastAPI()
    install_error_handlers(app, logging.getLogger("test"))

    @app.get("/limit")
    def limit():
        raise OperationalError(DAILY)

    @app.get("/upstream")
    def upstream():
        try:
            raise PromptRegistryError("alias not set")
        except PromptRegistryError as exc:
            raise HTTPException(502, str(exc)) from exc

    @app.get("/bad")
    def bad():
        raise HTTPException(400, "unknown model: x")

    return TestClient(app, raise_server_exceptions=False)


def test_api_answers_with_the_notice_and_no_raw_text(caplog):
    client = _app()
    with caplog.at_level(logging.ERROR):
        response = client.get("/limit")
    assert response.status_code == 503
    detail = response.json()["detail"]
    assert detail["code"] == "daily_compute_limit" and detail["retryable"] is True
    assert "databricks.sql" not in response.text and "BAD_REQUEST" not in response.text
    assert any(getattr(r, "reference", None) == detail["reference"] for r in caplog.records)


def test_endpoint_status_is_kept_and_4xx_wording_is_untouched():
    client = _app()
    upstream = client.get("/upstream")
    assert upstream.status_code == 502 and upstream.json()["detail"]["code"] == "not_published"
    bad = client.get("/bad")
    assert bad.status_code == 400 and bad.json() == {"detail": "unknown model: x"}


def test_chat_stream_errors_become_notices():
    async def events():
        yield {"type": "error", "category": "rate_limit", "message": "429 raw upstream text"}
        raise OperationalError(DAILY)

    async def read():
        return [frame async for frame in _sse(events())]

    frames = [json.loads(f.split("data: ", 1)[1]) for f in asyncio.run(read())]
    assert [f["code"] for f in frames] == ["rate_limited", "daily_compute_limit"]
    assert all(f["type"] == "error" and "raw upstream" not in f["message"] for f in frames)


def test_dataset_listing_says_when_saved_datasets_are_missing():
    from types import SimpleNamespace
    from lighthouse_poc.api.use_case_service import UseCaseService

    def failing_list(use_cases, strict=False):
        raise OperationalError(DAILY)

    fake = SimpleNamespace(
        use_case_shapes=lambda cases=None: [{"name": "uc"}],
        use_cases=lambda: [{"name": "uc", "dataset": {"cases": 3, "version": "seed", "source": "s.jsonl"}}],
        datasets_service=SimpleNamespace(list=failing_list),
        logger=logging.getLogger("t"),
    )
    listing = UseCaseService.datasets_listing(fake)
    assert [d["name"] for d in listing["datasets"]] == ["golden:uc"]  # seeds still shown
    assert listing["notice"]["code"] == "daily_compute_limit"
    assert "could not be loaded" in listing["notice"]["message"]
