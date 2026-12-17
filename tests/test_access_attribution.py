"""Org attribution (AC9, ADR-028): tags, Kong header, invocation rows, usage views per org."""
import logging

from lighthouse_poc.access.model import DEFAULT_ORG_ID
from lighthouse_poc.gateway import CALL_TAGS_HEADER, ORG_HEADER, REQUEST_TAGS_HEADER, request_tag_headers
from lighthouse_poc.platform.dialect import DatabricksDialect
from lighthouse_poc.platform.gateway_usage import GatewayUsageSync
from lighthouse_poc.platform.queries import PlatformQueries
from lighthouse_poc.platform.usage_recorder import to_invocation
from lighthouse_poc.usage import CallRecord, UsageContext, UsageTracker, context_from_profile, org_scope
from lighthouse_poc.config import load_profile
from tests.test_access_enforcement import Person, _app

Q = PlatformQueries(obs="cat.ai_observability", mkt="cat.ai_marketplace", dialect=DatabricksDialect())


def test_every_call_carries_an_org_and_a_request_scope_changes_it():
    tracker = UsageTracker(context_from_profile(load_profile("local", env={})))
    _, context, tags, _ = tracker.begin("small")
    assert tags["lh_org"] == DEFAULT_ORG_ID and context.principal_id is None
    with org_scope("group-benefits", "p-1"):
        _, context, tags, _ = tracker.begin("small")
    assert tags["lh_org"] == "group-benefits" and context.principal_id == "p-1"
    assert "p-1" not in tags.values()                                  # the principal is never a tag


def test_invocation_rows_hold_org_and_principal():
    record = CallRecord("e1", UsageContext(org_id="group-benefits", principal_id="p-1"), "small", "svc")
    row = to_invocation(record)
    assert (row.org_id, row.principal_id) == ("group-benefits", "p-1")
    assert row.request_tags()["lh_org"] == "group-benefits"


def test_kong_gets_the_org_header_and_unity_gateway_the_tag():
    assert request_tag_headers("kong", {"lh_org": "group-benefits", "lh_use_case": "x"}) == {
        ORG_HEADER: "group-benefits", CALL_TAGS_HEADER: '{"lh_org": "group-benefits", "lh_use_case": "x"}'}
    assert "group-benefits" in request_tag_headers("unity_gateway", {"lh_org": "group-benefits"})[REQUEST_TAGS_HEADER]
    assert request_tag_headers("mock", {"lh_org": "x"}) == {}


def test_gateway_usage_copy_keeps_the_org_tag():
    sql = GatewayUsageSync(_names(), logging.getLogger("t")).statement()
    assert "request_tags['lh_org'] AS org_id" in sql and "s.org_id" in sql


def _names():
    from lighthouse_poc.platform.runtime import platform_names
    return platform_names(load_profile("local-postgres", env={}))


def test_org_predicate_default_org_includes_unattributed_calls():
    other = Q.org_events("group-benefits")
    assert other.startswith("event_id IN (") and "org_id = 'group-benefits'" in other
    default = Q.org_events(DEFAULT_ORG_ID)
    assert default.startswith("(event_id IS NULL OR event_id NOT IN (") and "org_id <> 'agenticplatform'" in default
    assert "= 'group-benefits'" in Q.org_chargeback(90, "group-benefits")


def test_org_members_see_only_their_orgs_usage_and_platform_roles_choose():
    app, _, _ = _app()
    gb = Person(app, "gb-admin", org="group-benefits")
    calls = {}

    def fake_recent(limit=50, org_id=None):
        calls["org"] = org_id
        return []
    _patch_services(app, "usage_recent", fake_recent)
    gb.get("/api/usage/recent?org_id=agenticplatform")
    assert calls["org"] == "group-benefits"                          # asked for another org: own org only
    admin = Person(app, "platform-admin")
    admin.get("/api/usage/recent?org_id=group-benefits")
    assert calls["org"] == "group-benefits"
    admin.get("/api/usage/recent")
    assert calls["org"] is None                                      # platform roles: every org


def test_audit_mode_does_not_restrict_usage():
    app, _, _ = _app("audit")
    calls = {}
    _patch_services(app, "usage_recent", lambda limit=50, org_id=None: calls.setdefault("org", org_id) and [])
    Person(app, "gb-admin", org="group-benefits").get("/api/usage/recent")
    assert calls["org"] is None


def _patch_services(app, name, fn):
    for route in app.routes:
        endpoint = getattr(route, "endpoint", None)
        cells = getattr(endpoint, "__closure__", None) or ()
        for cell in cells:
            target = cell.cell_contents
            if type(target).__name__ == "AppServices":
                setattr(target, name, fn)
                return
    raise AssertionError("services not found")
