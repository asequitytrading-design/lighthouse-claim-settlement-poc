import { Person } from "../../api";
import { Badge } from "../ui";
import { ROLE_LABEL } from "./RoleGuide";

export const th = "text-left font-medium px-3 py-2";

export const td = "px-3 py-2 align-top";

export const DEFAULT_ORG_ID = "agenticplatform";

export const DEFAULT_ORG_LOCKED = "Platform Team comes with the platform, so it cannot be renamed or suspended.";

export const ROLE_NAME = (role: string) => ROLE_LABEL[role] ?? role.replace("_", " ");

export const SUPERADMINS_ONLY = "Only a superadmin manages this person.";

export const STATUS_TONE: Record<string, string> = { active: "ok", invited: "accent", suspended: "warn" };

export const nameOf = (p: Person) => p.display_name || p.email || p.principal_id;

export const when = (value: string | null) => (value ? value.replace("T", " ").slice(0, 16) : "never");

export function RoleBadges({ person }: { person: Person }) {
  return (
    <span className="inline-flex flex-wrap gap-1">
      {person.roles.map((r) =>
        r.source === "idp_group" ? (
          <Badge key={r.binding_id} tone="muted" title="From an identity-provider group: it follows the group">
            {ROLE_NAME(r.role)} (group)
          </Badge>
        ) : (
          <Badge key={r.binding_id} tone="accent">
            {ROLE_NAME(r.role)}
          </Badge>
        ),
      )}
      {!person.roles.length && <span className="text-xs text-muted">no role</span>}
    </span>
  );
}

export const NAME_RULE =
  "2 to 60 characters: letters, digits, spaces and & - ' . ( ) , only. Capital letters and extra spaces do not make a name different.";
