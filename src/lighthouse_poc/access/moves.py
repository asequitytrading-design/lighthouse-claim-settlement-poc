"""Moving a person to another organization: superadmins only (item UM4, UM-D12, ADR-044).

A move is deliberate and complete, and leaves nothing in the old organization without an owner:

  roles      the person's roles in the old organization end; the roles chosen for the new one are granted (at least one);
             both through ``AccessAdmin.grant`` / ``revoke`` (``BindingRules``: the last org admin holds). Platform roles
             do not change.
  home       ``principal.home_org_id`` becomes the new organization (UM-D1).
  owned      the prompts, datasets and use cases they own in the old organization stay there and get the owner the
             superadmin picks among its members who change prompts; the shares given to the person there end; their past
             work keeps their name. Agents and scorers they registered stay with the old organization, whose org admins
             can change them (``agent.edit``, ``scorer.edit``); the impact says so.
  sessions   end, so the next sign-in opens the new organization.

Refused (``PersonMoveRefused``, a ``BindingChangeRefused`` with its rule): moving themselves, an ``invited`` or a
suspended person, into the same or a suspended organization, the last org admin of the old organization, without a
reason of at least 5 characters, without roles, without a new owner while they own something, with an owner who is not
a member who changes prompts.

One move at a time: a lock per person inside one server process; across processes the first step is a conditional
change of the home organization (only while it is still the old one), so a second move that planned before the first
finished changes nothing and sees ``PersonChanged``. A rule refusing a grant or revoke while the steps run (the
person changed meanwhile) is reported the same way.

Done as one unit: each step registers its undo; when a step fails, the undos run in reverse order and the person stays
where they were. Ending the sessions comes last because it cannot be undone. The audit gets one ``person.move`` event
at platform scope (superadmins and auditors read it; org admins never learn where the person went) with the old and new
organization IDs and the reason's length (never its text), plus the usual grant and revoke events in each organization.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Callable, Sequence

from ..logging_config import get_logger
from .errors import AccessError, BindingChangeRefused, PermissionDenied
from .model import Binding, Principal, PrincipalKind, Resource, Scope, Share
from .people import INVITED, SUSPENDED, PersonNotFound
from .policy import would_leave_no_admin
from .sharing import PERSON, PROMPT, PromptSharing, short

if TYPE_CHECKING:
    from .admin import AccessAdmin
    from .store import Organization

LOG = get_logger("lighthouse_poc.access.moves")
REASON_MIN, REASON_MAX = 5, 500
MOVE = "person.move"
OWNED_KINDS = (PROMPT, "dataset", "usecase")  # what has an owner in ``org_resource``


class PersonMoveRefused(BindingChangeRefused):
    """A move UM-D12 does not allow; ``notice_message`` says why in words for the superadmin."""

    def __init__(self, rule: str, reason: str):
        super().__init__(rule, reason)
        self.notice_message = reason[0].upper() + reason[1:] + ". Nothing was changed."


class PersonChanged(AccessError):
    """Someone else moved or changed this person a moment ago; nothing was moved."""

    rule = "person_changed"


@dataclass
class MovePlan:
    """What a move would do, read with the checks of the move itself. ``refusals`` empty: it can be done."""

    person: Principal
    from_org: "Organization"
    to_org: "Organization | None"
    roles: list[str] = field(default_factory=list)
    ending: list[Binding] = field(default_factory=list)  # roles in the old organization
    owned: list[tuple[str, str]] = field(
        default_factory=list
    )  # (kind, name) they own there: prompts, datasets, use cases
    shares: list[Share] = field(default_factory=list)  # shares given to them there
    owners: list[tuple[str, str]] = field(default_factory=list)  # (principal_id, name): who may own the prompts
    sessions: int = 0
    refusals: list[PersonMoveRefused] = field(default_factory=list)

    @property
    def group_roles(self) -> list[str]:
        return sorted({b.role for b in self.ending if b.source == "idp_group"})

    def refuse(self, rule: str, reason: str) -> None:
        self.refusals.append(PersonMoveRefused(rule, reason))


class _Journal:
    """The undos of the steps done so far; ``undo`` runs them newest first and never stops at a failing one."""

    def __init__(self) -> None:
        self._steps: list[tuple[str, Callable[[], object]]] = []

    def add(self, label: str, undo: Callable[[], object]) -> None:
        self._steps.append((label, undo))

    def undo(self, principal_id: str) -> int:
        failed = 0
        for label, step in reversed(self._steps):
            try:
                step()
            except Exception:  # noqa: BLE001 - every undo is tried; each failure is logged
                failed += 1
                LOG.exception("person_move_undo_failed", extra={"principal_id": principal_id, "step": label})
        return failed


class PersonMover:
    """Plans and does moves for ``AccessAdmin`` (its ``grant``, ``revoke``, audit and store)."""

    _locks: dict[str, threading.Lock] = {}
    _guard = threading.Lock()

    def __init__(self, admin: "AccessAdmin"):
        self.admin = admin
        self.store = admin.store

    @classmethod
    def _lock(cls, principal_id: str) -> threading.Lock:
        with cls._guard:
            return cls._locks.setdefault(principal_id, threading.Lock())

    # ------------------------------------------------------------------ plan
    def plan(
        self,
        actor: Principal | None,
        principal_id: str,
        to_org_id: str | None,
        roles: Sequence[str] = (),
        new_owner_id: str | None = None,
        reason: str | None = None,
        form: bool = True,
    ) -> MovePlan:
        """The plan and every refusal. ``form`` False (the impact before the form is filled in): the reason, roles and
        new owner are not checked yet. Raises ``PermissionDenied`` for anyone but a superadmin and ``PersonNotFound``."""
        self.admin.authorizer.require(actor, "access.grant.any", Resource.platform())
        person = self.store.get_principal(principal_id)
        if person is None or person.kind is not PrincipalKind.USER:
            raise PersonNotFound("no such person")
        if actor is not None and actor.principal_id == principal_id:
            raise PersonMoveRefused("self_change", "nobody moves themselves; another superadmin can move you")
        from_id = person.home_org_id or next(iter(self.store.org_ids_of(principal_id)), None)
        from_org = self.store.get_org(from_id) if from_id else None
        if from_org is None:
            raise PersonNotFound("this person has no organization yet")
        to_org = self.store.get_org(to_org_id) if to_org_id else None
        if to_org_id and to_org is None:
            raise PersonNotFound("no such organization")
        now = self.store.clock()
        plan = MovePlan(person, from_org, to_org)
        plan.ending = [
            b
            for b in self.store.bindings_for(principal_id)
            if b.scope == Scope.org(from_org.org_id) and b.effective(now)
        ]
        plan.owned = sorted(
            (kind, name)
            for kind in OWNED_KINDS
            for name, (org, owner) in self.store.resource_map(kind).items()
            if org == from_org.org_id and owner == principal_id
        )
        plan.shares = [
            s
            for s in self.store.shares_for(PROMPT, principal_id, [])
            if s.grantee_type == PERSON and s.org_id == from_org.org_id
        ]
        plan.owners = [
            (m.principal_id, m.name)
            for m in PromptSharing(self.store, self.admin.authorizer).members(from_org.org_id)
            if m.can_edit and m.principal_id != principal_id
        ]
        plan.sessions = self.store.open_sessions(principal_id)
        self._check_person(actor, plan, now)
        if to_org is not None:
            self._check_target(plan)
        if form:
            self._check_form(actor, plan, roles, new_owner_id, reason)
        return plan

    def _check_person(self, actor: Principal | None, plan: MovePlan, now) -> None:
        person = plan.person
        if person.status == INVITED:
            plan.refuse(
                "person_invited",
                "this person has not signed in yet; remove them and add them to the other organization instead",
            )
        elif person.status == SUSPENDED or not person.active:
            plan.refuse("person_suspended", "this person is suspended; reactivate them before moving them")
        in_scope = self.store.bindings_in_scope(Scope.org(plan.from_org.org_id))
        if any(would_leave_no_admin(in_scope, b, now) for b in plan.ending):
            plan.refuse(
                "last_admin",
                f"this person is the last org admin of {plan.from_org.name}; give another person that role first",
            )

    @staticmethod
    def _check_target(plan: MovePlan) -> None:
        if plan.to_org.org_id == plan.from_org.org_id:
            plan.refuse("same_org", f"this person already belongs to {plan.from_org.name}")
        elif not plan.to_org.active:
            plan.refuse("org_suspended", f"{plan.to_org.name} is suspended; nobody is moved into it")

    def _check_form(
        self,
        actor: Principal | None,
        plan: MovePlan,
        roles: Sequence[str],
        new_owner_id: str | None,
        reason: str | None,
    ) -> None:
        if plan.to_org is None:
            plan.refuse("no_org", "choose the organization to move them to")
        if len((reason or "").strip()) < REASON_MIN:
            plan.refuse("reason_short", f"give a reason of at least {REASON_MIN} characters; it is kept in the audit")
        elif len(reason or "") > REASON_MAX:
            plan.refuse("reason_long", f"keep the reason under {REASON_MAX} characters")
        if not roles:
            plan.refuse("no_role", "choose at least one role in the new organization")
        else:
            try:
                plan.roles = self.admin._org_roles(roles)
            except BindingChangeRefused as exc:
                plan.refuse(exc.rule, exc.reason)
        if plan.owned:
            if not new_owner_id:
                plan.refuse(
                    "owner_required",
                    f"they own {len(plan.owned)} item{'s' if len(plan.owned) != 1 else ''} "
                    f"in {plan.from_org.name}; choose who owns them next",
                )
            elif new_owner_id not in {pid for pid, _ in plan.owners}:
                plan.refuse(
                    "owner_invalid", f"the new owner must be a member of {plan.from_org.name} who changes prompts"
                )
        if plan.refusals or plan.to_org is None:
            return
        try:  # the rules every grant and revoke checks
            self.admin._check_grants(actor, plan.person.principal_id, plan.roles, Scope.org(plan.to_org.org_id))
            in_scope = self.store.bindings_in_scope(Scope.org(plan.from_org.org_id))
            for binding in plan.ending:
                self.admin.rules.check_revoke(
                    actor, self.admin._actor_bindings(actor), binding, in_scope, self.store.clock()
                )
        except BindingChangeRefused as exc:
            plan.refuse(exc.rule, exc.reason)

    # ------------------------------------------------------------------ move
    def move(
        self,
        actor: Principal | None,
        principal_id: str,
        to_org_id: str,
        roles: Sequence[str],
        new_owner_id: str | None,
        reason: str,
        from_org_id: str | None = None,
    ) -> Principal:
        """Do the move as one unit. ``from_org_id`` is the organization the superadmin saw the person in: when the
        person is no longer there (someone else moved them meanwhile), ``PersonChanged``."""
        lock = self._lock(principal_id)
        if not lock.acquire(timeout=10):
            raise PersonChanged("another change of this person is still running")
        try:
            try:
                plan = self.plan(actor, principal_id, to_org_id, roles, new_owner_id, reason)
                if from_org_id is not None and plan.from_org.org_id != from_org_id:
                    raise PersonChanged("this person is no longer in the organization you saw them in")
                if plan.refusals:
                    raise plan.refusals[0]
            except (AccessError, PermissionDenied) as exc:
                self.admin._refuse(MOVE, actor, None, principal_id, exc)  # platform scope, like the move
                raise
            self._apply(actor, plan, new_owner_id, reason)
            return self.store.get_principal(principal_id) or plan.person
        finally:
            lock.release()

    def _apply(self, actor: Principal, plan: MovePlan, new_owner_id: str | None, reason: str) -> None:
        pid, old, new = plan.person.principal_id, plan.from_org.org_id, plan.to_org.org_id
        journal = _Journal()
        by = actor.principal_id
        if not self.store.move_home_org(pid, plan.person.home_org_id, new):  # the claim: first, and only once
            self.admin._audit(MOVE, actor, None, "principal", pid, "deny", PersonChanged.rule)
            raise PersonChanged("someone else moved or changed this person a moment ago")
        journal.add("home", lambda: self.store.move_home_org(pid, new, plan.person.home_org_id))
        try:
            for role in plan.roles:
                granted = self.admin.grant(actor, pid, role, Scope.org(new))
                journal.add("grant", lambda b=granted: self.store.revoke_binding(b.binding_id, "person.move.undo"))
            for binding in plan.ending:
                self.admin.revoke(actor, binding.binding_id)
                journal.add(
                    "revoke",
                    lambda b=binding: self.store.add_binding(
                        pid, b.role, b.scope, "person.move.undo", source=b.source, expires_at=b.expires_at
                    ),
                )
            for kind, name in plan.owned:
                self.store.reown_resource(kind, name, old, new_owner_id)
                journal.add("owner", lambda k=kind, n=name: self.store.reown_resource(k, n, old, pid))
                if kind != PROMPT:
                    continue
                for share in self.store.shares_of(PROMPT, name):  # the new owner needs no share
                    if (share.grantee_type, share.grantee_id) == (PERSON, new_owner_id):
                        self._end_share(share, by, journal)
            for share in plan.shares:
                self._end_share(share, by, journal)
            self.store.end_sessions(pid)  # last: cannot be undone
        except Exception as exc:
            failed = journal.undo(pid)
            self.admin._audit(
                MOVE, actor, None, "principal", pid, "deny", "undone" if not failed else "undo_incomplete"
            )
            LOG.error(
                "person_move_failed",
                extra={
                    "principal_id": pid,
                    "org_id": old,
                    "to_org_id": new,
                    "undo_failures": failed,
                    "error_category": type(exc).__name__,
                },
            )
            if isinstance(exc, BindingChangeRefused) and not isinstance(exc, PersonMoveRefused):
                raise PersonChanged("someone else changed this person's roles a moment ago") from exc
            raise
        self.admin._audit(
            MOVE,
            actor,
            None,
            "principal",
            pid,
            "allow",
            f"from_org={old};to_org={new};roles={len(plan.roles)};owned={len(plan.owned)};"
            f"shares={len(plan.shares)};reason_length={len(reason.strip())}",
        )
        LOG.info(
            "person_moved",
            extra={
                "principal_id": pid,
                "org_id": old,
                "to_org_id": new,
                "roles": len(plan.roles),
                "owned": len(plan.owned),
                "shares": len(plan.shares),
            },
        )

    def _end_share(self, share: Share, by: str, journal: _Journal) -> None:
        self.store.revoke_share(share.share_id, by)
        journal.add(
            "share",
            lambda s=share: self.store.add_share(
                s.resource_type,
                s.resource_name,
                s.org_id,
                s.grantee_type,
                s.grantee_id,
                s.access,
                s.outside,
                s.shared_by or by,
            ),
        )


def prompt_names(names: Sequence[str]) -> list[str]:
    """Names as people read them (without catalog and schema)."""
    return [short(n) for n in names]


__all__ = ["MOVE", "OWNED_KINDS", "MovePlan", "PersonChanged", "PersonMoveRefused", "PersonMover", "prompt_names"]
