"""SQL of the access-control tables (revision 0010, ADR-028), one method per question or write.

Same contract as :mod:`lighthouse_poc.platform.queries`: ANSI SQL with vendor differences in the
dialect, every value rendered through ``dialect.literal`` (never formatted in), relations from the
profile's platform names. The store (``lighthouse_poc.access.store``) is the only caller.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Iterable, Mapping

from .dialect import DatabricksDialect, SqlDialect
from .scd2 import Scd2Change, retire_values

# org_resource is SCD2 since revision 0019 (ADR-037): readers take the current row, changes add a version
ORG_RESOURCE_COLUMNS = [
    "resource_type",
    "resource_name",
    "org_id",
    "owner_principal_id",
    "created_at",
    "status",
    "updated_at",
    "is_active",
    "retired_at",
    "retired_by",
    "valid_from",
    "valid_to",
    "is_current",
]

ORG_COLUMNS = "org_id, slug, name, status, self_approval, created_by, created_at"
PRINCIPAL_COLUMNS = (
    "principal_id, kind, email, email_key, display_name, status, home_org_id, owner_principal_id, "
    "created_at, last_sign_in_at"
)
BINDING_COLUMNS = (
    "binding_id, principal_id, role, scope_type, scope_id, source, granted_by, granted_at, "
    "expires_at, revoked_at, revoked_by"
)
MAPPING_COLUMNS = "mapping_id, issuer, idp_group, org_id, role, created_by, created_at"
SESSION_COLUMNS = "session_hash, principal_id, active_org_id, provider, issued_at, last_seen_at, expires_at, revoked_at"


def _prefixed(prefix: str, columns: str) -> str:
    """``a, b`` -> ``x.a AS x_a, x.b AS x_b``: one row that carries the columns of several tables."""
    return ", ".join(f"{prefix}.{c.strip()} AS {prefix}_{c.strip()}" for c in columns.split(","))


AUDIT_COLUMNS = (
    "event_id, occurred_at, actor_principal_id, action, org_id, target_type, target_id, outcome, reason, request_id"
)
SHARE_COLUMNS = (
    "share_id, resource_type, resource_name, org_id, grantee_type, grantee_id, access, outside, shared_by, shared_at"
)
MAX_PAGE = 500


@dataclass
class AccessQueries:
    mkt: str  # <catalog>.<prefix>ai_marketplace
    dialect: SqlDialect = field(default_factory=DatabricksDialect)

    # ---------------------------------------------------------------- helpers
    def _lit(self, value: Any) -> str:
        return self.dialect.literal(value)

    def _insert(self, table: str, row: Mapping[str, Any]) -> str:
        return (
            f"INSERT INTO {self.mkt}.{table} ({', '.join(row)}) "
            f"VALUES ({', '.join(self._lit(v) for v in row.values())})"
        )

    def _page(self, limit: int, offset: int) -> str:
        return self.dialect.page(max(1, min(int(limit), MAX_PAGE)), max(0, int(offset)))

    def _in(self, column: str, values: Iterable[str]) -> str:
        items = sorted({str(v) for v in values})
        return f"{column} IN ({', '.join(self._lit(v) for v in items)})" if items else "1 = 0"

    # ---------------------------------------------------------- organizations
    def org(self, org_id: str) -> str:
        return f"SELECT {ORG_COLUMNS} FROM {self.mkt}.organization WHERE org_id = {self._lit(org_id)}"

    def org_by_slug(self, slug: str) -> str:
        return f"SELECT {ORG_COLUMNS} FROM {self.mkt}.organization WHERE slug = {self._lit(slug)}"

    def orgs_by_name_key(self, name_key: str) -> str:
        """Organizations whose name compares equal (UM-D4)."""
        return f"SELECT {ORG_COLUMNS} FROM {self.mkt}.organization WHERE name_key = {self._lit(name_key)}"

    def orgs(self, limit: int, offset: int, org_ids: Iterable[str] | None = None) -> str:
        where = f" WHERE {self._in('org_id', org_ids)}" if org_ids is not None else ""
        return f"SELECT {ORG_COLUMNS} FROM {self.mkt}.organization{where} ORDER BY name, org_id {self._page(limit, offset)}"

    def org_count(self, org_ids: Iterable[str] | None = None) -> str:
        where = f" WHERE {self._in('org_id', org_ids)}" if org_ids is not None else ""
        return f"SELECT count(*) AS n FROM {self.mkt}.organization{where}"

    def insert_org(self, row: Mapping[str, Any]) -> str:
        return self._insert("organization", row)

    def delete_org(self, org_id: str) -> str:
        """Only to take back a create that lost a race on the name."""
        return f"DELETE FROM {self.mkt}.organization WHERE org_id = {self._lit(org_id)}"

    def rename_org(self, org_id: str, name: str, name_key: str) -> str:
        return (
            f"UPDATE {self.mkt}.organization SET name = {self._lit(name)}, name_key = {self._lit(name_key)} "
            f"WHERE org_id = {self._lit(org_id)}"
        )

    def set_org_status(self, org_id: str, status: str) -> str:
        return f"UPDATE {self.mkt}.organization SET status = {self._lit(status)} WHERE org_id = {self._lit(org_id)}"

    def set_org_self_approval(self, org_id: str, value: str) -> str:
        return (
            f"UPDATE {self.mkt}.organization SET self_approval = {self._lit(value)} WHERE org_id = {self._lit(org_id)}"
        )

    # ------------------------------------------------------------- principals
    def principal(self, principal_id: str) -> str:
        return f"SELECT {PRINCIPAL_COLUMNS} FROM {self.mkt}.principal WHERE principal_id = {self._lit(principal_id)}"

    def principal_by_email(self, email: str) -> str:
        """Active or disabled user principals with this e-mail (CLI sign-in, AC8)."""
        return (
            f"SELECT {PRINCIPAL_COLUMNS} FROM {self.mkt}.principal "
            f"WHERE LOWER(email) = LOWER({self._lit(email)}) AND kind = 'user'"
        )

    def principals_by_email_key(self, key: str) -> str:
        """User principals whose address compares equal (UM-D3); one at most once revision 0035 is applied."""
        return (
            f"SELECT {PRINCIPAL_COLUMNS} FROM {self.mkt}.principal "
            f"WHERE email_key = {self._lit(key)} AND kind = 'user' ORDER BY created_at, principal_id"
        )

    def update_person(
        self, principal_id: str, display_name: str, email: str | None = None, email_key: str | None = None
    ) -> str:
        mail = f", email = {self._lit(email)}, email_key = {self._lit(email_key)}" if email is not None else ""
        return (
            f"UPDATE {self.mkt}.principal SET display_name = {self._lit(display_name)}{mail} "
            f"WHERE principal_id = {self._lit(principal_id)}"
        )

    def set_home_org(self, principal_id: str, org_id: str) -> str:
        return (
            f"UPDATE {self.mkt}.principal SET home_org_id = {self._lit(org_id)} "
            f"WHERE principal_id = {self._lit(principal_id)}"
        )

    def move_home_org(self, principal_id: str, from_org_id: str | None, to_org_id: str) -> str:
        """The home organization changes only while it is still ``from_org_id`` (UM4: one move at a time)."""
        was = f"home_org_id = {self._lit(from_org_id)}" if from_org_id else "home_org_id IS NULL"
        return (
            f"UPDATE {self.mkt}.principal SET home_org_id = {self._lit(to_org_id)} "
            f"WHERE principal_id = {self._lit(principal_id)} AND {was}"
        )

    def delete_principal(self, principal_id: str) -> str:
        """Only for a person who never signed in (``invited``), or to take back an add that lost a race."""
        return f"DELETE FROM {self.mkt}.principal WHERE principal_id = {self._lit(principal_id)}"

    def _people_where(self, org_id: str, q: str | None, status: str | None) -> str:
        """People of one organization: their home is here, or they hold a role here (people in two organizations
        from before UM2 show in both)."""
        where = (
            f"(p.home_org_id = {self._lit(org_id)} OR p.principal_id IN (SELECT b.principal_id FROM "
            f"{self.mkt}.role_binding b WHERE b.scope_type = 'org' AND b.scope_id = {self._lit(org_id)} "
            f"AND b.revoked_at IS NULL))"
        )
        if status:
            where += f" AND p.status = {self._lit(status)}"
        if q:
            like = self._lit(f"%{q.lower()}%")
            where += f" AND (LOWER(p.email) LIKE {like} OR LOWER(p.display_name) LIKE {like})"
        return where

    def people(self, org_id: str, limit: int, offset: int, q: str | None = None, status: str | None = None) -> str:
        cols = ", ".join(f"p.{c.strip()}" for c in PRINCIPAL_COLUMNS.split(","))
        return (
            f"SELECT {cols} FROM {self.mkt}.principal p WHERE {self._people_where(org_id, q, status)} "
            f"ORDER BY LOWER(COALESCE(p.display_name, p.email, p.principal_id)), p.principal_id "
            f"{self._page(limit, offset)}"
        )

    def people_count(self, org_id: str, q: str | None = None, status: str | None = None) -> str:
        return f"SELECT count(*) AS n FROM {self.mkt}.principal p WHERE {self._people_where(org_id, q, status)}"

    def people_by_status(self, org_id: str) -> str:
        return (
            f"SELECT p.status, count(*) AS n FROM {self.mkt}.principal p WHERE {self._people_where(org_id, None, None)} "
            f"GROUP BY p.status"
        )

    def _platform_where(self, q: str | None) -> str:
        where = (
            f"p.principal_id IN (SELECT b.principal_id FROM {self.mkt}.role_binding b "
            f"WHERE b.scope_type = 'platform' AND b.revoked_at IS NULL)"
        )
        if q:
            like = self._lit(f"%{q.lower()}%")
            where += f" AND (LOWER(p.email) LIKE {like} OR LOWER(p.display_name) LIKE {like})"
        return where

    def platform_people(self, limit: int, offset: int, q: str | None = None) -> str:
        cols = ", ".join(f"p.{c.strip()}" for c in PRINCIPAL_COLUMNS.split(","))
        return (
            f"SELECT {cols} FROM {self.mkt}.principal p WHERE {self._platform_where(q)} "
            f"ORDER BY LOWER(COALESCE(p.display_name, p.email, p.principal_id)), p.principal_id "
            f"{self._page(limit, offset)}"
        )

    def platform_people_count(self, q: str | None = None) -> str:
        return f"SELECT count(*) AS n FROM {self.mkt}.principal p WHERE {self._platform_where(q)}"

    def bindings_of(self, principal_ids: Iterable[str]) -> str:
        """Unrevoked bindings of several principals (one page of people)."""
        return (
            f"SELECT {BINDING_COLUMNS} FROM {self.mkt}.role_binding "
            f"WHERE {self._in('principal_id', principal_ids)} AND revoked_at IS NULL ORDER BY granted_at, binding_id"
        )

    def open_session_count(self, principal_id: str, at: datetime) -> str:
        return (
            f"SELECT count(*) AS n FROM {self.mkt}.auth_session WHERE principal_id = {self._lit(principal_id)} "
            f"AND revoked_at IS NULL AND expires_at > {self._lit(at)}"
        )

    def principal_by_identity(self, issuer: str, subject: str) -> str:
        cols = ", ".join(f"p.{c.strip()}" for c in PRINCIPAL_COLUMNS.split(","))
        return (
            f"SELECT {cols} FROM {self.mkt}.principal p JOIN {self.mkt}.principal_identity i "
            f"ON i.principal_id = p.principal_id "
            f"WHERE i.issuer = {self._lit(issuer)} AND i.subject = {self._lit(subject)}"
        )

    def insert_principal(self, row: Mapping[str, Any]) -> str:
        return self._insert("principal", row)

    def record_sign_in(self, principal_id: str, email: str | None, display_name: str | None, at: datetime) -> str:
        return (
            f"UPDATE {self.mkt}.principal SET email = {self._lit(email)}, display_name = {self._lit(display_name)}, "
            f"last_sign_in_at = {self._lit(at)} WHERE principal_id = {self._lit(principal_id)}"
        )

    def activate_invited(self, principal_id: str) -> str:
        """First sign-in of a person added before it (UM-D2)."""
        return (
            f"UPDATE {self.mkt}.principal SET status = 'active' "
            f"WHERE principal_id = {self._lit(principal_id)} AND status = 'invited'"
        )

    def set_principal_status(self, principal_id: str, status: str) -> str:
        return (
            f"UPDATE {self.mkt}.principal SET status = {self._lit(status)} "
            f"WHERE principal_id = {self._lit(principal_id)}"
        )

    def insert_identity(self, row: Mapping[str, Any]) -> str:
        return self._insert("principal_identity", row)

    def touch_identity(self, issuer: str, subject: str, at: datetime) -> str:
        return (
            f"UPDATE {self.mkt}.principal_identity SET last_seen_at = {self._lit(at)} "
            f"WHERE issuer = {self._lit(issuer)} AND subject = {self._lit(subject)}"
        )

    # --------------------------------------------------------------- bindings
    def bindings_for(self, principal_id: str) -> str:
        """Unrevoked bindings of one principal (expiry is decided by the engine with its clock)."""
        return (
            f"SELECT {BINDING_COLUMNS} FROM {self.mkt}.role_binding "
            f"WHERE principal_id = {self._lit(principal_id)} AND revoked_at IS NULL"
        )

    def active_org_admin(self, org_id: str, role: str, at: datetime) -> str:
        """One row when the organization has an active admin (PF5): an unrevoked, unexpired ``role`` binding here held by
        a person whose status is active (NULL and the empty string are active, as ``_status`` reads them). One statement
        whatever the number of admins; the same rules as ``Binding.effective`` and ``Principal.active``."""
        return (
            f"SELECT b.binding_id FROM {self.mkt}.role_binding b "
            f"JOIN {self.mkt}.principal p ON p.principal_id = b.principal_id "
            f"WHERE b.scope_type = 'org' AND b.scope_id = {self._lit(org_id)} AND b.role = {self._lit(role)} "
            f"AND b.revoked_at IS NULL AND (b.expires_at IS NULL OR b.expires_at > {self._lit(at)}) "
            f"AND COALESCE(p.status, '') IN ('', 'active') {self._page(1, 0)}"
        )

    def bindings_in_scope(self, scope_type: str, scope_id: str | None) -> str:
        scope = "scope_id IS NULL" if scope_id is None else f"scope_id = {self._lit(scope_id)}"
        return (
            f"SELECT {BINDING_COLUMNS} FROM {self.mkt}.role_binding "
            f"WHERE scope_type = {self._lit(scope_type)} AND {scope} AND revoked_at IS NULL "
            f"ORDER BY role, principal_id"
        )

    def binding(self, binding_id: str) -> str:
        return f"SELECT {BINDING_COLUMNS} FROM {self.mkt}.role_binding WHERE binding_id = {self._lit(binding_id)}"

    def insert_binding(self, row: Mapping[str, Any]) -> str:
        return self._insert("role_binding", row)

    def revoke_binding(self, binding_id: str, by: str, at: datetime) -> str:
        return (
            f"UPDATE {self.mkt}.role_binding SET revoked_at = {self._lit(at)}, revoked_by = {self._lit(by)} "
            f"WHERE binding_id = {self._lit(binding_id)} AND revoked_at IS NULL"
        )

    def members(self, org_id: str, limit: int, offset: int) -> str:
        """People and services with any role in the org (one row per binding), newest grant first."""
        cols = ", ".join(f"b.{c.strip()}" for c in BINDING_COLUMNS.split(","))
        return (
            f"SELECT {cols}, p.email, p.display_name, p.kind, p.status AS principal_status "
            f"FROM {self.mkt}.role_binding b JOIN {self.mkt}.principal p ON p.principal_id = b.principal_id "
            f"WHERE b.scope_type = 'org' AND b.scope_id = {self._lit(org_id)} AND b.revoked_at IS NULL "
            f"ORDER BY b.granted_at DESC, b.binding_id {self._page(limit, offset)}"
        )

    def member_count(self, org_id: str) -> str:
        return (
            f"SELECT count(*) AS n FROM {self.mkt}.role_binding "
            f"WHERE scope_type = 'org' AND scope_id = {self._lit(org_id)} AND revoked_at IS NULL"
        )

    def member_org_ids(self, principal_id: str) -> str:
        return (
            f"SELECT DISTINCT scope_id AS org_id FROM {self.mkt}.role_binding "
            f"WHERE principal_id = {self._lit(principal_id)} AND scope_type = 'org' AND revoked_at IS NULL"
        )

    # ---------------------------------------------------------- group mapping
    def mappings_for_groups(self, issuer: str, groups: Iterable[str]) -> str:
        return (
            f"SELECT {MAPPING_COLUMNS} FROM {self.mkt}.idp_group_mapping "
            f"WHERE issuer = {self._lit(issuer)} AND {self._in('idp_group', groups)}"
        )

    def mappings_for_org(self, org_id: str | None) -> str:
        scope = "org_id IS NULL" if org_id is None else f"org_id = {self._lit(org_id)}"
        return f"SELECT {MAPPING_COLUMNS} FROM {self.mkt}.idp_group_mapping WHERE {scope} ORDER BY idp_group, role"

    def insert_mapping(self, row: Mapping[str, Any]) -> str:
        return self._insert("idp_group_mapping", row)

    def delete_mapping(self, mapping_id: str) -> str:
        return f"DELETE FROM {self.mkt}.idp_group_mapping WHERE mapping_id = {self._lit(mapping_id)}"

    # -------------------------------------------------------- org resources
    def org_resource(self, resource_type: str, resource_name: str) -> str:
        return (
            f"SELECT resource_type, resource_name, org_id, owner_principal_id, created_at, status, retired_at, "
            f"retired_by FROM {self.mkt}.org_resource WHERE resource_type = {self._lit(resource_type)} "
            f"AND resource_name = {self._lit(resource_name)} AND is_current = TRUE"
        )

    def resource_orgs(self, resource_type: str) -> str:
        """Every assigned resource of a type with its organization (list filtering, AC5)."""
        return (
            f"SELECT resource_name, org_id, owner_principal_id, status FROM {self.mkt}.org_resource "
            f"WHERE resource_type = {self._lit(resource_type)} AND is_current = TRUE"
        )

    def org_resources(self, resource_type: str, org_ids: Iterable[str]) -> str:
        return (
            f"SELECT resource_type, resource_name, org_id, owner_principal_id, created_at "
            f"FROM {self.mkt}.org_resource WHERE resource_type = {self._lit(resource_type)} "
            f"AND {self._in('org_id', org_ids)} AND is_current = TRUE ORDER BY resource_name"
        )

    def insert_org_resource(self, row: Mapping[str, Any]) -> str:
        return self._insert("org_resource", row)

    def _change(self, resource_type: str, resource_name: str) -> Scd2Change:
        return Scd2Change(
            f"{self.mkt}.org_resource",
            {"resource_type": resource_type, "resource_name": resource_name},
            ORG_RESOURCE_COLUMNS,
            self._lit,
        )

    def reown_org_resource(
        self, resource_type: str, resource_name: str, org_id: str, owner_principal_id: str | None, at: datetime
    ) -> list[str]:
        """A new owner for the resource, as a new SCD2 version of its row (the earlier owner stays in the history)."""
        return self._change(resource_type, resource_name).statements(
            {"org_id": org_id, "owner_principal_id": owner_principal_id, "updated_at": at}, at
        )

    def move_org_resource(self, resource_type: str, resource_name: str, org_id: str, at: datetime) -> list[str]:
        """Another organization: the former owner does not keep the resource (a new SCD2 version)."""
        return self._change(resource_type, resource_name).statements(
            {"org_id": org_id, "owner_principal_id": None, "updated_at": at}, at
        )

    def retire_org_resource(self, resource_type: str, resource_name: str, actor: str | None, at: datetime) -> list[str]:
        """Retire (ADR-037): status retired, is_active FALSE, retired_at; the row's history is kept."""
        return self._change(resource_type, resource_name).statements(
            retire_values(actor, at), at, only_if="status <> 'retired'"
        )

    # ----------------------------------------------------------------- shares
    def shares_for(self, resource_type: str, principal_id: str, org_ids: Iterable[str]) -> str:
        orgs = list(org_ids)
        everyone = f" OR (grantee_type = 'org' AND {self._in('grantee_id', orgs)})" if orgs else ""
        return (
            f"SELECT {SHARE_COLUMNS} FROM {self.mkt}.resource_share WHERE resource_type = {self._lit(resource_type)} "
            f"AND revoked_at IS NULL AND ((grantee_type = 'person' AND grantee_id = {self._lit(principal_id)}){everyone})"
        )

    def shares_of(self, resource_type: str, resource_name: str) -> str:
        return (
            f"SELECT {SHARE_COLUMNS} FROM {self.mkt}.resource_share WHERE resource_type = {self._lit(resource_type)} "
            f"AND resource_name = {self._lit(resource_name)} AND revoked_at IS NULL ORDER BY shared_at, share_id"
        )

    def insert_share(self, row: Mapping[str, Any]) -> str:
        return self._insert("resource_share", row)

    def revoke_share(self, share_id: str, by: str, at: datetime) -> str:
        return (
            f"UPDATE {self.mkt}.resource_share SET revoked_at = {self._lit(at)}, revoked_by = {self._lit(by)} "
            f"WHERE share_id = {self._lit(share_id)} AND revoked_at IS NULL"
        )

    # --------------------------------------------------------------- sessions
    def session(self, session_hash: str) -> str:
        return f"SELECT {SESSION_COLUMNS} FROM {self.mkt}.auth_session WHERE session_hash = {self._lit(session_hash)}"

    def session_context(self, session_hash: str) -> str:
        """The session, its person, their unrevoked bindings and the organizations those bindings name, in one
        statement (PF1, ADR-046): one row per binding (one row with empty ``b_`` and ``o_`` columns without any).
        Columns carry the prefix of their table: ``s_`` session, ``p_`` person, ``b_`` binding, ``o_`` organization."""
        return (
            f"SELECT {_prefixed('s', SESSION_COLUMNS)}, {_prefixed('p', PRINCIPAL_COLUMNS)}, "
            f"{_prefixed('b', BINDING_COLUMNS)}, {_prefixed('o', ORG_COLUMNS)} "
            f"FROM {self.mkt}.auth_session s "
            f"JOIN {self.mkt}.principal p ON p.principal_id = s.principal_id "
            f"LEFT JOIN {self.mkt}.role_binding b ON b.principal_id = p.principal_id AND b.revoked_at IS NULL "
            f"LEFT JOIN {self.mkt}.organization o ON b.scope_type = 'org' AND o.org_id = b.scope_id "
            f"WHERE s.session_hash = {self._lit(session_hash)}"
        )

    def insert_session(self, row: Mapping[str, Any]) -> str:
        return self._insert("auth_session", row)

    def touch_session(
        self,
        session_hash: str,
        at: datetime,
        active_org_id: str | None = None,
        only_if_older_than: datetime | None = None,
    ) -> str:
        org = f", active_org_id = {self._lit(active_org_id)}" if active_org_id is not None else ""
        older = f" AND last_seen_at < {self._lit(only_if_older_than)}" if only_if_older_than is not None else ""
        return (
            f"UPDATE {self.mkt}.auth_session SET last_seen_at = {self._lit(at)}{org} "
            f"WHERE session_hash = {self._lit(session_hash)} AND revoked_at IS NULL{older}"
        )

    def revoke_session(self, session_hash: str, at: datetime) -> str:
        return (
            f"UPDATE {self.mkt}.auth_session SET revoked_at = {self._lit(at)} "
            f"WHERE session_hash = {self._lit(session_hash)} AND revoked_at IS NULL"
        )

    def revoke_sessions_of(self, principal_id: str, at: datetime) -> str:
        return (
            f"UPDATE {self.mkt}.auth_session SET revoked_at = {self._lit(at)} "
            f"WHERE principal_id = {self._lit(principal_id)} AND revoked_at IS NULL"
        )

    # ------------------------------------------------------------------ audit
    def insert_audit(self, row: Mapping[str, Any]) -> str:
        return self._insert("access_audit", row)

    def audit(self, limit: int, offset: int, org_ids: Iterable[str] | None = None) -> str:
        where = f" WHERE {self._in('org_id', org_ids)}" if org_ids is not None else ""
        return (
            f"SELECT {AUDIT_COLUMNS} FROM {self.mkt}.access_audit{where} "
            f"ORDER BY occurred_at DESC, event_id {self._page(limit, offset)}"
        )

    def audit_of_request(self, request_id: str, action: str) -> str:
        """The events one request or job wrote with ``action`` (Q9: a people import's rows, by its job ID)."""
        return (
            f"SELECT {AUDIT_COLUMNS} FROM {self.mkt}.access_audit "
            f"WHERE request_id = {self._lit(request_id)} AND action = {self._lit(action)} ORDER BY occurred_at, event_id"
        )

    def audit_count(self, org_ids: Iterable[str] | None = None) -> str:
        where = f" WHERE {self._in('org_id', org_ids)}" if org_ids is not None else ""
        return f"SELECT count(*) AS n FROM {self.mkt}.access_audit{where}"
