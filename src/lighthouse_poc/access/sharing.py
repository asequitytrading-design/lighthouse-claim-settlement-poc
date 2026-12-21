"""Who sees and changes a prompt (ADR-043, X-44): its owner, the people it is shared with, and the roles that see every
prompt of their organization (``prompt.view.all``: org admins, reviewers and the platform roles).

  full     the owner, or a role with ``prompt.view.all``: the person's role decides what they may do
  edit     shared with "can edit": also new versions, evaluations and, where the role has it, the review
  view     shared with "can view" inside the organization: read it, try it in the Playground, clone it
  outside  shared with a person of another organization, always view only: its text and versions, nothing the
           organization recorded about it (runs, reviews, agents); cloning makes a copy in their own organization
  none     anything else; the same answer as for a prompt that does not exist

A share never gives more than the person's role allows, and one given inside the organization ends with the membership.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Callable, Iterable

from .authorizer import Authorizer
from .errors import AccessError, NotSignedIn
from .model import (
    DEFAULT_ORG_ID,
    EDIT,
    FULL,
    NO_ACCESS,
    OUTSIDE,
    VIEW,
    Principal,
    PrincipalKind,
    Resource,
    ScopeType,
    Share,
)
from .policy import RbacPolicyEngine

PROMPT = "prompt"
SEE_ALL, SHARE, ASSIGN_OWNER = "prompt.view.all", "prompt.share", "prompt.owner.assign"
PERSON, ORG = "person", "org"
MAX_MEMBERS = 500


class ShareRefused(AccessError):
    """The prompt cannot be shared like this; the message says why, in words for the person."""


def short(name: str) -> str:
    return str(name or "").split(".")[-1]


class ResourceNames:
    """Rows of one resource type by name. A name without a row of its own uses the row with the same short name
    (callers name a prompt with or without its catalog and schema)."""

    def __init__(self, rows: dict[str, tuple[str, str | None]]):
        self.rows = rows
        self._by_short: dict[str, str] = {}
        for name in sorted(rows, key=lambda n: (n.count("."), n)):
            self._by_short.setdefault(short(name), name)

    def key(self, name: str) -> str | None:
        return name if name in self.rows else self._by_short.get(short(name))

    def get(self, name: str) -> tuple[str, str | None]:
        """(organization, owner); without a row: Platform Team, nobody."""
        key = self.key(name)
        return self.rows[key] if key is not None else (DEFAULT_ORG_ID, None)

    def __contains__(self, name: str) -> bool:
        return self.key(name) is not None


class PromptAccess:
    """What one person may do with prompts. Owners, shares and roles are read once, on first use."""

    def __init__(self, store, authorizer: Authorizer, principal: Principal):
        self.store, self.principal = store, principal
        self._engine = (
            authorizer.engine
            if isinstance(authorizer.engine, RbacPolicyEngine)
            else RbacPolicyEngine(authorizer.catalog)
        )
        now = authorizer.clock()
        self._held = [b for b in authorizer.bindings.bindings_for(principal.principal_id) if b.effective(now)]
        self._now = now
        self._member_of = {b.scope.id for b in self._held if b.scope.type is ScopeType.ORG}
        self._names: ResourceNames | None = None
        self._shares: dict[str, list[Share]] | None = None
        self._broad: dict[str, bool] = {}
        self._orgs: dict[str, object] = {}

    @property
    def names(self) -> ResourceNames:
        if self._names is None:
            self._names = ResourceNames(self.store.resource_map(PROMPT))
        return self._names

    def _shared(self, key: str) -> list[Share]:
        if self._shares is None:
            self._shares = {}
            for s in self.store.shares_for(
                PROMPT, self.principal.principal_id, sorted(i for i in self._member_of if i)
            ):
                self._shares.setdefault(s.resource_name, []).append(s)
        return self._shares.get(key, [])

    def org(self, org_id: str):
        if org_id not in self._orgs:
            self._orgs[org_id] = self.store.get_org(org_id)
        return self._orgs[org_id]

    def _sees_all(self, org_id: str) -> bool:
        if org_id not in self._broad:
            self._broad[org_id] = (
                SEE_ALL in self._engine.effective_permissions(self.principal, self._held, org_id, self._now).all
            )
        return self._broad[org_id]

    def level(self, name: str) -> str:
        org_id, owner = self.names.get(name)
        if self._sees_all(org_id):
            return FULL
        shares = self._shared(self.names.key(name) or name)
        if org_id in self._member_of:
            if owner == self.principal.principal_id:
                return FULL
            found = {s.access for s in shares}
            return EDIT if "edit" in found else VIEW if found else NO_ACCESS
        org = self.org(org_id)
        return OUTSIDE if any(s.outside for s in shares) and (org is None or org.active) else NO_ACCESS

    def is_owner(self, name: str) -> bool:
        return self.names.get(name)[1] == self.principal.principal_id

    def resource(self, name: str) -> Resource:
        org_id, owner = self.names.get(name)
        org = self.org(org_id)
        return Resource(
            PROMPT, name, org_id=org_id, owner_id=owner, org_active=org.active if org else True, level=self.level(name)
        )


@dataclass(frozen=True)
class Member:
    """A person of the organization a prompt can be shared with or given to."""

    principal_id: str
    name: str
    email: str | None
    roles: tuple[str, ...]
    can_edit: bool


class PromptSharing:
    """Shares and owners of prompts. Every change is checked here and written to the access audit."""

    def __init__(self, store, authorizer: Authorizer):
        self.store, self.authorizer = store, authorizer

    def _resource(self, actor: Principal | None, name: str) -> Resource:
        if actor is None:
            raise NotSignedIn("sign in to share a prompt")
        return PromptAccess(self.store, self.authorizer, actor).resource(name)

    def _audit(self, action: str, actor: str | None, org_id: str, name: str, reason: str) -> None:
        self.store.record_event(action, actor, org_id, PROMPT, name, "allow", reason)

    # ------------------------------------------------------------------ read
    def members(self, org_id: str) -> list[Member]:
        rows, _ = self.store.members(org_id, MAX_MEMBERS, 0)
        people: dict[str, Member] = {}
        for r in rows:
            if r.get("principal_status") != "active" or (r.get("kind") or "user") != PrincipalKind.USER.value:
                continue
            role = self.authorizer.catalog.role(r["role"])
            edits = bool(role and role.grants("prompt.edit"))
            found = people.get(r["principal_id"])
            people[r["principal_id"]] = (
                replace(found, roles=tuple(sorted({*found.roles, r["role"]})), can_edit=found.can_edit or edits)
                if found
                else Member(
                    r["principal_id"],
                    r.get("display_name") or r.get("email") or "Unnamed person",
                    r.get("email"),
                    (r["role"],),
                    edits,
                )
            )
        return sorted(people.values(), key=lambda m: m.name.lower())

    def listing(self, actor: Principal | None, name: str) -> dict:
        """The share dialog: the owner, who has access, whom it can be shared with."""
        resource = self._resource(actor, name)
        self.authorizer.require(actor, SHARE, resource)
        members = self.members(resource.org_id)
        by_id = {m.principal_id: m for m in members}
        org = self.store.get_org(resource.org_id)
        shares = []
        for s in self._active(name):
            member = by_id.get(s.grantee_id)
            person = None if s.grantee_type == ORG else self.store.get_principal(s.grantee_id)
            shares.append(
                {
                    "share_id": s.share_id,
                    "grantee_type": s.grantee_type,
                    "grantee_id": s.grantee_id,
                    "access": s.access,
                    "outside": s.outside and member is None,
                    "name": f"Everyone in {org.name if org else resource.org_id}"
                    if s.grantee_type == ORG
                    else (person.display_name or person.email or "Unnamed person")
                    if person
                    else "Unknown person",
                    "email": person.email if person else None,
                    "can_edit": s.grantee_type == ORG or bool(member and member.can_edit),
                    # shared inside the organization with someone who has left it, or whose account is disabled
                    "active": s.grantee_type == ORG or bool(person and person.active and (member or s.outside)),
                }
            )
        owner = self.store.get_principal(resource.owner_id) if resource.owner_id else None
        return {
            "name": name,
            "org": {"org_id": resource.org_id, "name": org.name if org else resource.org_id},
            "owner": {"principal_id": owner.principal_id, "name": owner.display_name or owner.email or "Unnamed person"}
            if owner
            else None,
            "shares": sorted(shares, key=lambda s: (s["grantee_type"] != ORG, s["outside"], s["name"].lower())),
            "people": [m.__dict__ for m in members if m.principal_id != resource.owner_id],
            "can_assign_owner": self.authorizer.allows(actor, ASSIGN_OWNER, resource),
        }

    def _active(self, name: str) -> list[Share]:
        names = ResourceNames(self.store.resource_map(PROMPT))
        return self.store.shares_of(PROMPT, names.key(name) or name)

    # ----------------------------------------------------------------- share
    def share(
        self,
        actor: Principal | None,
        name: str,
        access: str,
        principal_id: str | None = None,
        email: str | None = None,
        everyone: bool = False,
    ) -> None:
        """With a member (``principal_id``), everyone in the organization, or a person outside it by e-mail. Sharing
        again with the same one changes the access."""
        resource = self._resource(actor, name)
        self.authorizer.require(actor, SHARE, resource)
        if access not in ("view", "edit"):
            raise ShareRefused("Choose Can view or Can edit.")
        outside = False
        if everyone:
            grantee_type, grantee = ORG, resource.org_id
        else:
            members = {m.principal_id: m for m in self.members(resource.org_id)}
            grantee_type, grantee = PERSON, principal_id or self._by_email(email)
            member = members.get(grantee)
            if grantee == resource.owner_id:
                raise ShareRefused("This person owns the prompt, so they already have full access.")
            if member is None and principal_id:
                raise ShareRefused(
                    "This person is not a member of the organization any more. Please reload and choose again."
                )
            outside = member is None
            if outside and access != "view":
                raise ShareRefused(
                    "This person is not in the prompt's organization. Outside the organization a prompt "
                    "can only be shared as Can view."
                )
            if member is not None and access == "edit" and not member.can_edit:
                raise ShareRefused(
                    f"{member.name} has a role that does not change prompts. Please share it as Can view, or "
                    "ask an administrator of the organization for a developer role first."
                )
        key = self._own_row(name, resource.org_id, resource.owner_id)
        same = [
            s for s in self.store.shares_of(PROMPT, key) if (s.grantee_type, s.grantee_id) == (grantee_type, grantee)
        ]
        if len(same) == 1 and (same[0].access, same[0].outside) == (access, outside):
            return
        for earlier in same:
            self.store.revoke_share(earlier.share_id, actor.principal_id)
        self.store.add_share(PROMPT, key, resource.org_id, grantee_type, grantee, access, outside, actor.principal_id)
        self._audit(
            SHARE,
            actor.principal_id,
            resource.org_id,
            key,
            f"{access} {'outside' if outside else grantee_type} {grantee}",
        )

    def _by_email(self, email: str | None) -> str:
        wanted = (email or "").strip()
        if not wanted:
            raise ShareRefused("Choose a person, or enter their e-mail address.")
        found = [p for p in self.store.find_by_email(wanted) if p.active]
        if len(found) != 1:
            raise ShareRefused(
                "No active person with this e-mail address has signed in yet. Please check the address, or "
                "ask them to sign in once and share again."
            )
        return found[0].principal_id

    def stop(self, actor: Principal | None, name: str, share_id: str) -> None:
        resource = self._resource(actor, name)
        self.authorizer.require(actor, SHARE, resource)
        found = next((s for s in self._active(name) if s.share_id == share_id), None)
        if found is None:
            return  # ended already: what the person asked for
        self.store.revoke_share(share_id, actor.principal_id)
        self._audit(
            SHARE,
            actor.principal_id,
            resource.org_id,
            found.resource_name,
            f"stopped {found.grantee_type} {found.grantee_id}",
        )

    # ----------------------------------------------------------------- owner
    def set_owner(self, actor: Principal | None, name: str, principal_id: str) -> None:
        """Give the prompt to another member. The former owner keeps "can edit" until someone removes it."""
        resource = self._resource(actor, name)
        self.authorizer.require(actor, ASSIGN_OWNER, resource)
        member = next((m for m in self.members(resource.org_id) if m.principal_id == principal_id), None)
        if member is None or not member.can_edit:
            raise ShareRefused(
                "The owner must be a member of the prompt's organization with a role that changes prompts "
                "(developer or organization administrator)."
            )
        if principal_id != resource.owner_id:
            self._give(name, resource.org_id, resource.owner_id, principal_id, actor.principal_id)

    def _give(self, name: str, org_id: str, former: str | None, owner: str, by: str) -> None:
        key = name
        if name in self.store.resource_map(PROMPT):
            self.store.reown_resource(PROMPT, name, org_id, owner)
        else:
            self.store.assign_resource(PROMPT, name, org_id, owner)
        for s in self.store.shares_of(PROMPT, key):  # the new owner needs no share
            if (s.grantee_type, s.grantee_id) in ((PERSON, owner), (PERSON, former)):
                self.store.revoke_share(s.share_id, by)
        if former:
            self.store.add_share(PROMPT, key, org_id, PERSON, former, "edit", False, by)
        self._audit(ASSIGN_OWNER, None if by == "system" else by, org_id, key, f"owner {owner}")

    def assign_unowned(
        self,
        names: Iterable[str],
        owner: Principal,
        by: str = "system",
        report: Callable[[str], None] = lambda name: None,
    ) -> list[str]:
        """Give every prompt without an owner to a member of its organization (command line and local setup: whoever
        runs it already holds the database). Prompts of other organizations are left alone."""
        done = []
        for name in sorted(names, key=lambda n: (n.count("."), n)):
            rows = ResourceNames(self.store.resource_map(PROMPT))
            org_id, current = rows.rows.get(name) or (rows.get(name)[0], None)
            member = next((m for m in self.members(org_id) if m.principal_id == owner.principal_id), None)
            if current or member is None or not member.can_edit:
                continue
            self._give(name, org_id, None, owner.principal_id, by)
            done.append(name)
            report(name)
        return done

    def _own_row(self, name: str, org_id: str, owner: str | None) -> str:
        """The prompt's own row in org_resource: shares hang on it. A prompt that only borrowed the row of another
        with the same short name gets its own first, so sharing one never shares the other."""
        if name not in self.store.resource_map(PROMPT):
            self.store.assign_resource(PROMPT, name, org_id, owner)
        return name
