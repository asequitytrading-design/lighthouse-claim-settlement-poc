"""Access-control core (AC1, ADR-028): role catalog, RBAC engine, fixed rules, rollout modes.

The role matrix below is the one in docs/spec-access-control.md; a change to config/access/roles.yaml
that changes what a role may do fails here until the spec and this table agree.
"""

import logging
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml

from lighthouse_poc.access import (
    DEFAULT_ORG_ID,
    AccessMode,
    Authorizer,
    Binding,
    BindingChangeRefused,
    BindingRules,
    InMemoryBindings,
    NotSignedIn,
    PermissionDenied,
    Principal,
    RbacPolicyEngine,
    Resource,
    RoleCatalog,
    RoleCatalogError,
    Scope,
    SeparationOfDutiesViolation,
    build_authorizer,
    would_leave_no_admin,
)
from lighthouse_poc.config import load_profile
from lighthouse_poc.exceptions import ConfigurationError

NOW = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)
ORG_A, ORG_B = DEFAULT_ORG_ID, "group-benefits"
CATALOG = RoleCatalog.load()
ENGINE = RbacPolicyEngine(CATALOG)


def who(pid: str, active: bool = True) -> Principal:
    return Principal(pid, email=None, active=active)


def bound(pid: str, role: str, scope: Scope | None = None, **kw) -> Binding:
    platform = CATALOG.role(role).scope.value == "platform"
    return Binding(pid, role, scope or (Scope.platform() if platform else Scope.org(ORG_A)), **kw)


def decide(pid, bindings, permission, resource):
    return ENGINE.decide(who(pid), bindings, permission, resource, NOW)


USE_CASE = Resource("usecase", "uc1", org_id=ORG_A, owner_id="someone-else")
VERSION = Resource("prompt_version", "p1/3", org_id=ORG_A, author_ids=frozenset({"author"}))
ORG_RES = Resource.org(ORG_A)
PLATFORM = Resource.platform()

# (permission, resource) -> roles that may, on a resource they neither own nor authored
MATRIX = {
    ("org.create", PLATFORM): {"superadmin"},
    ("org.manage", ORG_RES): {"superadmin"},
    ("org.member.manage", ORG_RES): {"superadmin", "org_admin"},
    ("org.settings.manage", ORG_RES): {"superadmin", "org_admin"},
    ("usecase.create", ORG_RES): {"org_admin", "developer"},
    ("usecase.edit", USE_CASE): {"org_admin"},
    ("dataset.record.edit", Resource("dataset", "d1", org_id=ORG_A)): {"org_admin"},
    ("eval.run", ORG_RES): {"org_admin", "developer", "reviewer"},
    ("agent.invoke", Resource("agent", "copilot", org_id=ORG_A)): {"org_admin", "developer", "reviewer"},
    ("prompt.version.approve", VERSION): {"org_admin", "developer", "reviewer"},  # AC13
    ("prompt.version.publish", VERSION): {"org_admin", "developer", "reviewer"},  # AC13
    ("prompt.version.reject", VERSION): {"org_admin", "developer", "reviewer"},  # AC13
    ("registry.view", ORG_RES): {"superadmin", "auditor", "org_admin", "developer", "reviewer", "viewer"},
    ("prompt.view.all", ORG_RES): {"superadmin", "auditor", "org_admin", "reviewer"},  # ADR-043
    ("prompt.share", ORG_RES): {"superadmin", "org_admin"},  # developers: their own
    ("prompt.owner.assign", ORG_RES): {"superadmin", "org_admin"},
    ("dashboard.view", ORG_RES): {"superadmin", "auditor", "org_admin", "developer", "reviewer", "viewer"},
    ("error.details.view", ORG_RES): {"superadmin", "org_admin"},
    ("access.audit.view", ORG_RES): {"superadmin", "auditor", "org_admin"},
    ("job.view", ORG_RES): {"superadmin", "auditor", "org_admin", "developer", "reviewer", "viewer"},  # Q2: own jobs
    ("job.view.all", ORG_RES): {"superadmin", "auditor", "org_admin"},
    ("job.cancel", Resource("job", "j1", org_id=ORG_A, owner_id="someone-else")): {"superadmin", "org_admin"},
}
ROLES = ["superadmin", "auditor", "org_admin", "developer", "reviewer", "viewer"]


@pytest.mark.parametrize("permission,resource", list(MATRIX), ids=[p for p, _ in MATRIX])
@pytest.mark.parametrize("role", ROLES)
def test_role_matrix(role, permission, resource):
    decision = decide("p", [bound("p", role)], permission, resource)
    expected = role == "superadmin" or role in MATRIX[(permission, resource)]  # ADR-045: superadmin, every cell
    assert decision.allowed is expected, decision


# ------------------------------------------------------------------ catalog
def test_shipped_catalog_loads_and_every_permission_is_used():
    used = set().union(*(r.all_permissions() for r in CATALOG.roles.values()))
    assert used == set(CATALOG.permissions)
    assert set(CATALOG.roles) == set(ROLES) | {"model_council"}  # MM8: tested on its own in test_model_register.py


def _catalog(mutate):
    data = yaml.safe_load(Path("config/access/roles.yaml").read_text())
    mutate(data)
    return RoleCatalog.from_dict(data)


def test_platform_role_approves_only_with_override():
    with pytest.raises(RoleCatalogError, match="cannot approve or publish"):
        _catalog(lambda d: d["roles"]["auditor"]["permissions"].append("prompt.version.approve"))


def test_star_holds_every_permission_new_ones_included():
    """ADR-045: the superadmin's ["*"] covers every permission, also one added to the catalog later."""

    def add(d):
        d["permissions"]["brand.new"] = "A permission added later"

    catalog = _catalog(add)
    assert catalog.role("superadmin").permissions == frozenset(catalog.permissions)
    assert "brand.new" in catalog.role("superadmin").permissions


def test_unknown_permission_in_role_is_refused():
    with pytest.raises(RoleCatalogError, match="unknown permissions"):
        _catalog(lambda d: d["roles"]["viewer"]["permissions"].append("everything.do"))


def test_catalog_needs_org_admin_and_superadmin():
    with pytest.raises(RoleCatalogError, match="org_admin"):
        _catalog(lambda d: d["roles"].pop("org_admin"))


def test_unknown_permission_in_a_check_is_a_configuration_error():
    with pytest.raises(RoleCatalogError):
        decide("p", [bound("p", "org_admin")], "prompt.version.aprove", VERSION)


# ---------------------------------------------------------------- the rules
def test_deny_by_default_without_bindings():
    assert decide("p", [], "registry.view", ORG_RES).rule == "no_role"


def test_not_signed_in():
    d = ENGINE.decide(None, [], "registry.view", ORG_RES, NOW)
    assert not d and d.rule == "not_signed_in"


def test_org_role_does_not_reach_another_org():
    other = Resource.org(ORG_B)
    assert decide("p", [bound("p", "org_admin")], "registry.view", ORG_RES)
    assert not decide("p", [bound("p", "org_admin")], "registry.view", other)


def test_platform_roles_reach_every_org():
    assert decide("p", [bound("p", "auditor")], "eval.view", Resource.org(ORG_B))


@pytest.mark.parametrize("role", ["org_admin", "developer", "reviewer"])
@pytest.mark.parametrize("permission", ["prompt.version.approve", "prompt.version.publish"])
def test_separation_of_duties(role, permission):
    """Where the org blocks self-approval (``self_approval`` False on the resource) the author is refused."""
    d = decide("author", [bound("author", role)], permission, VERSION)
    assert not d and d.rule == "separation_of_duties"


@pytest.mark.parametrize("role", ["org_admin", "developer", "reviewer"])
@pytest.mark.parametrize("permission", ["prompt.version.approve", "prompt.version.publish"])
def test_self_approval_where_the_org_allows_it(role, permission):
    """AC-D11 (ADR-029): with self-approval allowed the author's own role decides; nobody else changes."""
    allowed = replace(VERSION, self_approval=True)
    assert decide("author", [bound("author", role)], permission, allowed)
    assert allowed.self_approved_by("author") and not allowed.self_approved_by("someone")
    assert not decide("author", [bound("author", "viewer")], permission, allowed)
    assert decide("root", [bound("root", "superadmin")], permission, allowed).rule == "override"  # ADR-045


def test_viewer_is_read_only():
    """The viewer role holds view permissions only: it creates, edits, runs and approves nothing."""
    viewer = CATALOG.role("viewer")
    assert viewer.all_permissions() and all(p.endswith(".view") for p in viewer.all_permissions())


def test_org_admin_approves_another_persons_version():
    assert decide("admin", [bound("admin", "org_admin")], "prompt.version.approve", VERSION)


def test_superadmin_may_do_everything_everywhere():
    """ADR-045: the superadmin is granted every permission, past separation of duties, sharing and suspension."""
    root = [bound("root", "superadmin")]
    for permission in CATALOG.permissions:
        assert decide("root", root, permission, VERSION).rule == "override", permission
    own_work = Resource("prompt_version", "p1/4", org_id=ORG_A, author_ids=frozenset({"root"}), self_approval=False)
    assert decide("root", root, "prompt.version.approve", own_work)


def test_auditor_gets_no_override():
    assert decide("aud", [bound("aud", "auditor")], "prompt.version.approve", VERSION).rule == "no_role"


def test_developer_edits_own_and_shared_only():
    dev = [bound("dev", "developer")]
    owned = Resource("usecase", "mine", org_id=ORG_A, owner_id="dev")
    assert decide("dev", dev, "usecase.edit", owned).rule == "org_role_own"
    assert not decide("dev", dev, "usecase.edit", USE_CASE)
    shared = dev + [bound("dev", "developer", Scope.resource("usecase", "uc1"))]
    assert decide("dev", shared, "usecase.edit", USE_CASE)


def test_expired_and_revoked_bindings_do_not_count():
    past = NOW - timedelta(minutes=1)
    assert not decide("p", [bound("p", "viewer", expires_at=past)], "registry.view", ORG_RES)
    assert not decide("p", [bound("p", "viewer", revoked_at=past)], "registry.view", ORG_RES)
    assert decide("p", [bound("p", "viewer", expires_at=NOW + timedelta(days=1))], "registry.view", ORG_RES)


def test_disabled_principal_is_denied():
    d = ENGINE.decide(who("p", active=False), [bound("p", "org_admin")], "registry.view", ORG_RES, NOW)
    assert d.rule == "principal_disabled"


def test_suspended_org_denies_members_but_platform_can_reactivate():
    suspended = Resource.org(ORG_A, active=False)
    assert decide("a", [bound("a", "org_admin")], "registry.view", suspended).rule == "org_suspended"
    assert decide("r", [bound("r", "superadmin")], "org.manage", suspended)
    assert decide("r", [bound("r", "superadmin")], "org.member.manage", suspended).rule == "override"  # ADR-045
    assert not decide("aud", [bound("aud", "auditor")], "org.member.manage", suspended)


def test_role_bound_at_the_wrong_scope_grants_nothing():
    assert not decide("p", [Binding("p", "superadmin", Scope.org(ORG_A))], "org.create", PLATFORM)
    assert not decide("p", [Binding("p", "org_admin", Scope.platform())], "registry.view", ORG_RES)


def test_effective_permissions_per_org():
    perms = ENGINE.effective_permissions(who("dev"), [bound("dev", "developer")], ORG_A, NOW)
    assert "usecase.create" in perms.all and "usecase.edit" in perms.own
    assert "usecase.edit" in perms.as_dict()["own"]
    assert not ENGINE.effective_permissions(who("dev"), [bound("dev", "developer")], ORG_B, NOW).all


# ------------------------------------------------------------ binding rules
RULES = BindingRules(CATALOG, ENGINE)


def test_nobody_changes_their_own_roles():
    with pytest.raises(BindingChangeRefused) as err:
        RULES.check_grant(who("admin"), [bound("admin", "org_admin")], "admin", "developer", Scope.org(ORG_A), NOW)
    assert err.value.rule == "self_change"


def test_a_superadmin_gives_themselves_org_roles_but_not_platform_roles():
    """ADR-045: the superadmin adds or drops their own developer, reviewer or org admin role; never a platform role."""
    root = [bound("root", "superadmin")]
    for role in ("developer", "reviewer", "org_admin"):
        RULES.check_grant(who("root"), root, "root", role, Scope.org(ORG_A), NOW)
    RULES.check_revoke(who("root"), root, Binding("root", "developer", Scope.org(ORG_A)), [], NOW)
    with pytest.raises(BindingChangeRefused) as err:
        RULES.check_grant(who("root"), root, "root", "auditor", Scope.platform(), NOW)
    assert err.value.rule == "self_change"


def test_org_admin_grants_org_roles_in_own_org_only():
    admin = [bound("admin", "org_admin")]
    RULES.check_grant(who("admin"), admin, "dev", "developer", Scope.org(ORG_A), NOW)
    RULES.check_grant(who("admin"), admin, "dev", "org_admin", Scope.org(ORG_A), NOW)
    with pytest.raises(BindingChangeRefused, match="not_grantable"):
        RULES.check_grant(who("admin"), admin, "dev", "developer", Scope.org(ORG_B), NOW)
    with pytest.raises(BindingChangeRefused, match="not_grantable"):
        RULES.check_grant(who("admin"), admin, "dev", "superadmin", Scope.platform(), NOW)


def test_superadmin_grants_anywhere_and_developer_nowhere():
    RULES.check_grant(who("root"), [bound("root", "superadmin")], "x", "reviewer", Scope.org(ORG_B), NOW)
    RULES.check_grant(who("root"), [bound("root", "superadmin")], "x", "auditor", Scope.platform(), NOW)
    with pytest.raises(BindingChangeRefused, match="not_grantable"):
        RULES.check_grant(who("dev"), [bound("dev", "developer")], "x", "viewer", Scope.org(ORG_A), NOW)


def test_owner_shares_own_resource():
    mine = Resource("usecase", "mine", org_id=ORG_A, owner_id="dev")
    RULES.check_grant(
        who("dev"),
        [bound("dev", "developer")],
        "peer",
        "developer",
        Scope.resource("usecase", "mine"),
        NOW,
        resource=mine,
    )
    with pytest.raises(BindingChangeRefused, match="not_grantable"):
        RULES.check_grant(
            who("dev"),
            [bound("dev", "developer")],
            "peer",
            "org_admin",
            Scope.resource("usecase", "mine"),
            NOW,
            resource=mine,
        )


def test_last_org_admin_cannot_be_revoked():
    last = Binding("admin", "org_admin", Scope.org(ORG_A), binding_id="b1")
    root = [bound("root", "superadmin")]
    with pytest.raises(BindingChangeRefused, match="last_admin"):
        RULES.check_revoke(who("root"), root, last, [last], NOW)
    second = Binding("admin2", "org_admin", Scope.org(ORG_A), binding_id="b2")
    RULES.check_revoke(who("root"), root, last, [last, second], NOW)


def test_same_admin_with_two_bindings_still_counts():
    manual = Binding("admin", "org_admin", Scope.org(ORG_A), binding_id="b1", source="manual")
    group = Binding("admin", "org_admin", Scope.org(ORG_A), binding_id="b2", source="idp_group")
    assert not would_leave_no_admin([manual, group], manual, NOW)
    expired = Binding("other", "org_admin", Scope.org(ORG_A), binding_id="b3", expires_at=NOW)
    assert would_leave_no_admin([manual, expired], manual, NOW)


def test_last_superadmin_cannot_be_revoked():
    a = Binding("root", "superadmin", Scope.platform(), binding_id="s1")
    b = Binding("root2", "superadmin", Scope.platform(), binding_id="s2")
    with pytest.raises(BindingChangeRefused, match="last_admin"):
        RULES.check_revoke(who("root2"), [b], a, [a], NOW)
    RULES.check_revoke(who("root2"), [b], a, [a, b], NOW)


# --------------------------------------------------------------- authorizer
def _authorizer(mode, bindings=(), logger=None):
    return Authorizer(CATALOG, InMemoryBindings(bindings), mode=mode, logger=logger, clock=lambda: NOW)


def test_mode_off_allows_but_validates_names():
    auth = _authorizer("off")
    assert auth.require(None, "prompt.version.approve", VERSION).rule == "access_off"
    with pytest.raises(RoleCatalogError):
        auth.check(None, "no.such.permission", VERSION)


def test_mode_audit_lets_through_and_logs_would_deny(caplog):
    auth = _authorizer("audit", logger=logging.getLogger("test.access"))
    with caplog.at_level(logging.INFO, logger="test.access"):
        d = auth.require(who("p"), "prompt.version.approve", VERSION)
    assert d.allowed and not d.enforced and d.rule == "no_role"
    record = next(r for r in caplog.records if r.getMessage() == "access_decision")
    assert record.access_outcome == "would_deny" and record.principal_id == "p"
    assert not hasattr(record, "email")


def test_mode_enforce_raises_typed_errors():
    auth = _authorizer("enforce", [bound("author", "reviewer"), bound("v", "viewer")])
    with pytest.raises(NotSignedIn):
        auth.require(None, "registry.view", ORG_RES)
    with pytest.raises(SeparationOfDutiesViolation):
        auth.require(who("author"), "prompt.version.approve", VERSION)
    with pytest.raises(PermissionDenied) as err:
        auth.require(who("v"), "eval.run", ORG_RES)
    assert err.value.decision.rule == "no_role"
    assert auth.require(who("v"), "registry.view", ORG_RES)


def test_privileged_allowed_decisions_are_audited():
    seen = []

    class Sink:
        def record(self, decision, resource, mode):
            seen.append((decision.permission, decision.allowed))

    auth = Authorizer(
        CATALOG, InMemoryBindings([bound("r", "reviewer")]), mode="enforce", audit=Sink(), clock=lambda: NOW
    )
    auth.check(who("r"), "registry.view", ORG_RES)
    auth.check(who("r"), "prompt.version.approve", VERSION)
    assert seen == [("prompt.version.approve", True)]


def test_permissions_for_the_ui():
    auth = _authorizer("enforce", [bound("r", "reviewer")])
    assert "prompt.version.approve" in auth.permissions(who("r"), ORG_A).all


# ------------------------------------------------------------------ profile
def test_profiles_default_to_access_off():
    profile = load_profile("local", env={})
    assert profile.access.mode == "off"
    assert build_authorizer(profile).mode is AccessMode.OFF


def test_profile_access_mode_is_validated(tmp_path):
    base = yaml.safe_load(Path("config/profiles/local.yaml").read_text())
    for mode, ok in (("enforce", True), ("sometimes", False)):
        base["access"] = {"mode": mode}
        path = tmp_path / f"p-{mode}.yaml"
        path.write_text(yaml.safe_dump(base))
        if ok:
            assert load_profile(str(path), env={}).access.mode == "enforce"
        else:
            with pytest.raises(ConfigurationError, match="access.mode"):
                load_profile(str(path), env={})
