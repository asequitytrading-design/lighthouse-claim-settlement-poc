import { ShieldCheck } from "lucide-react";
import { RoleInfo } from "../../api";
import { Card } from "../Page";
import { Badge } from "../ui";
import { th, td } from "./shared";

// Roles as tables (X-13): who each role is for, then what each role can do. Built from the role
// catalogue the API returns (config/access/roles.yaml), so the tables always match what is enforced.
export const ROLE_LABEL: Record<string, string> = {
  superadmin: "Superadmin",
  auditor: "Auditor",
  org_admin: "Org admin",
  developer: "Developer",
  reviewer: "Reviewer",
  viewer: "Viewer",
};

const CAPABILITIES: { label: string; permission: string; note?: string }[] = [
  { label: "Create, suspend and reactivate organizations", permission: "org.create" },
  { label: "Add members, grant roles, map identity-provider groups", permission: "org.member.manage" },
  { label: "Organization settings (self-approval)", permission: "org.settings.manage" },
  { label: "Create use cases, prompts, golden datasets and agents", permission: "prompt.create" },
  { label: "Change prompts, golden datasets, prompt scorers and agents", permission: "prompt.edit" },
  {
    label: "Label experiments and assign them to an organization",
    permission: "usecase.experiment.assign",
    note: "Organization admins: only those of Platform Team.",
  },
  {
    label: "Approve, reject and retire prompt scorer versions",
    permission: "scorer.version.approve",
    note: "After the prompt scorer passed its own examples; the same self-approval setting applies.",
  },
  { label: "Run evaluations and the Playground", permission: "eval.run" },
  { label: "Chat with agents", permission: "agent.invoke" },
  {
    label: "Approve, reject and publish prompt versions",
    permission: "prompt.version.approve",
    note: "Approving one's own version depends on the organization's self-approval setting.",
  },
  {
    label: "Share prompts",
    permission: "prompt.share",
    note: "Inside the organization as Can view or Can edit, outside as Can view only.",
  },
  { label: "Give a prompt another owner", permission: "prompt.owner.assign" },
  {
    label: "See every prompt of the organization",
    permission: "prompt.view.all",
    note: "Everyone else sees the prompts they own and the ones shared with them.",
  },
  { label: "Open the Prompt Registry, use cases, golden datasets and dashboards", permission: "registry.view" },
  { label: "Read the access audit", permission: "access.audit.view" },
  { label: "Open error details behind a notice", permission: "error.details.view" },
];

export function RoleGuide({ roles }: { roles: RoleInfo[] }) {
  if (!roles.length) return null;
  const cell = (r: RoleInfo, permission: string) =>
    r.permissions?.includes(permission) ? (
      <span className="text-ok font-medium" title="Yes">
        ✓
      </span>
    ) : r.own_permissions?.includes(permission) ? (
      <span className="text-xs text-muted">own and shared</span>
    ) : (
      <span className="text-muted">–</span>
    );
  return (
    <div className="mt-6 space-y-4">
      <Card>
        <div className="px-4 pt-3 pb-2 flex items-center gap-2 text-sm font-medium">
          <ShieldCheck size={14} className="text-accent" /> Roles
        </div>
        <table className="w-full text-sm">
          <thead className="text-xs text-muted border-y border-line">
            <tr>
              <th className={th}>Role</th>
              <th className={th}>Applies to</th>
              <th className={th}>Who it is for</th>
            </tr>
          </thead>
          <tbody>
            {roles.map((r) => (
              <tr key={r.name} className="border-b border-line last:border-0">
                <td className={`${td} font-medium whitespace-nowrap`}>{ROLE_LABEL[r.name] ?? r.name}</td>
                <td className={td}>
                  <Badge tone={r.scope === "platform" ? "accent" : "muted"}>
                    {r.scope === "platform" ? "every organization" : "one organization"}
                  </Badge>
                </td>
                <td className={`${td} text-muted`}>{r.description}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </Card>
      <Card>
        <div className="px-4 pt-3 pb-2 text-sm font-medium">What each role can do</div>
        <div className="overflow-x-auto scrollbar-thin">
          <table className="w-full text-sm">
            <thead className="text-xs text-muted border-y border-line">
              <tr>
                <th className={th}>Action</th>
                {roles.map((r) => (
                  <th key={r.name} className={`${th} text-center whitespace-nowrap`}>
                    {ROLE_LABEL[r.name] ?? r.name}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {CAPABILITIES.map((c) => (
                <tr key={c.permission} className="border-b border-line last:border-0">
                  <td className={td}>
                    {c.label}
                    {c.note && <div className="text-xs text-muted">{c.note}</div>}
                  </td>
                  {roles.map((r) => (
                    <td key={r.name} className={`${td} text-center`}>
                      {cell(r, c.permission)}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p className="text-xs text-muted px-4 py-3 border-t border-line">
          "Own and shared" means items the person created or that were shared with them.
        </p>
      </Card>
    </div>
  );
}
