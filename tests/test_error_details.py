"""Admin error details behind a notice (AC7, ADR-023 + ADR-028): only error.details.view sees them."""

import logging

import pytest

from fastapi.routing import APIRoute

from lighthouse_poc.api.error_details import ErrorDetailsStore, mask
from tests.test_access_enforcement import Person, _app

LOG = logging.getLogger("lighthouse_poc.test")


@pytest.fixture(autouse=True)
def _forget_test_route():
    yield
    from lighthouse_poc.api import permissions

    permissions.ROUTES.pop(("GET", "/api/test/boom"), None)


def _failing(app, secret="password=hunter2 for ops.person@corp.example"):
    """A route that logs a line and then fails, as a real endpoint would."""

    def boom():
        LOG.warning("loading_things", extra={"case_id": "CSET-STD-001"})
        raise RuntimeError(f"database said no ({secret})")

    app.router.routes.insert(0, APIRoute("/api/test/boom", boom, methods=["GET"]))
    from lighthouse_poc.api import permissions

    permissions.ROUTES[("GET", "/api/test/boom")] = permissions.SIGNED_IN


def _reference(app, persona):
    response = Person(app, persona, raise_server_exceptions=False).client.get("/api/test/boom")
    assert response.status_code == 500
    return response.json()["detail"]["reference"]


def test_org_admin_sees_the_actual_error_and_log_lines_masked():
    app, _, _ = _app("enforce")
    _failing(app)
    ref = _reference(app, "ap-developer")
    admin = Person(app, "ap-admin")
    detail = admin.get(f"/api/errors/{ref}")
    assert detail.status_code == 200
    body = detail.json()
    assert body["org_id"] == "agenticplatform" and body["path"] == "/api/test/boom"
    assert body["error"][0].startswith("builtins.RuntimeError: database said no")
    assert "hunter2" not in str(body) and "ops.person@corp.example" not in str(body)
    assert any("loading_things" in line and "CSET-STD-001" in line for line in body["log_lines"])
    assert body["traceback"]


def test_non_admins_never_receive_details_also_in_audit_mode():
    for mode in ("enforce", "audit"):
        app, _, _ = _app(mode)
        _failing(app)
        ref = _reference(app, "ap-developer")
        for who in ("ap-developer", "ap-reviewer", "ap-viewer", "auditor"):
            assert Person(app, who).get(f"/api/errors/{ref}").status_code == 404, (mode, who)


def test_other_org_admin_cannot_open_and_superadmin_can():
    app, _, _ = _app("enforce")
    _failing(app)
    ref = _reference(app, "ap-developer")
    assert Person(app, "gb-admin", org="group-benefits").get(f"/api/errors/{ref}").status_code == 404
    assert Person(app, "platform-admin").get(f"/api/errors/{ref}").status_code == 200


def test_unknown_reference_and_access_off_answer_not_found():
    app, _, _ = _app("enforce")
    admin = Person(app, "ap-admin")
    assert admin.get("/api/errors/deadbeef").status_code == 404
    assert admin.get("/api/errors/not-a-ref").status_code == 404
    off, _, _ = _app("off")
    from fastapi.testclient import TestClient

    assert TestClient(off).get("/api/errors/deadbeef").status_code == 404


def test_store_is_bounded_and_masks():
    store = ErrorDetailsStore(max_entries=2)
    for ref in ("aaaaaaaa", "bbbbbbbb", "cccccccc"):
        store.record(
            ref, ValueError("x"), code="unexpected", status=500, method="GET", path="/p", org_id=None, principal_id=None
        )
    assert store.get("aaaaaaaa") is None and store.get("cccccccc") is not None and len(store) == 2
    assert mask("Authorization: Bearer abcdefghijklmnop") == "Authorization: Bearer ***"
    assert mask("postgresql://user:pw123@host/db") == "postgresql://user:***@host/db"


# The two tests below run in this order (X-114): a command-line test sets the platform logger to CRITICAL, and
# left like that, the next test in the same process lost its warnings (the error details showed no log lines).
def test_a_test_may_leave_the_platform_logger_silenced():
    logging.getLogger("lighthouse_poc").setLevel(logging.CRITICAL)


def test_the_next_test_still_logs_its_warnings():
    assert LOG.isEnabledFor(logging.WARNING)
