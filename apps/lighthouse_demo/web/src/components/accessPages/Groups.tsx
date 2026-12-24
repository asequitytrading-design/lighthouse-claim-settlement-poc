import { Loader2, Plus, Trash2 } from "lucide-react";
import { useState } from "react";
import { access, Mapping, Org, RoleInfo } from "../../api";
import { ConfirmDialog } from "../Confirm";
import { Card } from "../Page";
import { Badge, btn, Empty, ErrorNotice, IconButton, Pagination, usePageState } from "../ui";
import { th, td } from "./shared";
import { useGroupMappings } from "./useAccessData";

export function Groups({ org, roles, manage }: { org: Org; roles: RoleInfo[]; manage: boolean }) {
  const [group, setGroup] = useState("");
  const [role, setRole] = useState("viewer");
  const { rows, error, setError, load } = useGroupMappings(org);
  const pager = usePageState([org.org_id, rows?.length]);
  const visible = (rows ?? []).slice(pager.offset, pager.offset + pager.size);
  const add = async () => {
    setError(null);
    try {
      await access.addMapping(org.org_id, group.trim(), role);
      setGroup("");
      load();
    } catch (e) {
      setError(e);
    }
  };
  const [removing, setRemoving] = useState<Mapping | null>(null);
  return (
    <Card>
      <div className="px-3 py-2 border-b border-line text-sm text-muted">
        Members of these identity-provider groups get the role in {org.name} when they sign in, and lose it when they leave the group.
      </div>
      <ErrorNotice error={error} className="m-3" compact />
      {manage && (
        <div className="flex flex-wrap items-end gap-2 px-3 py-3 border-b border-line text-sm">
          <label className="flex-1 min-w-[200px]">
            Group
            <input
              value={group}
              onChange={(e) => setGroup(e.target.value)}
              className="mt-1 w-full rounded-lg border border-line bg-bg px-3 py-1.5"
              placeholder="Group name in the identity provider"
            />
          </label>
          <label>
            Role
            <select
              value={role}
              onChange={(e) => setRole(e.target.value)}
              className="mt-1 block rounded-lg border border-line bg-bg px-3 py-1.5"
            >
              {roles.map((r) => (
                <option key={r.name} value={r.name}>
                  {r.name.replace("_", " ")}
                </option>
              ))}
            </select>
          </label>
          <button onClick={add} disabled={!group.trim()} className={btn.primary}>
            <Plus size={14} /> Map group
          </button>
        </div>
      )}
      {rows === null ? (
        <div className="p-6 grid place-items-center text-muted">
          <Loader2 size={16} className="animate-spin" />
        </div>
      ) : rows.length === 0 ? (
        <Empty>No groups are mapped to {org.name} yet.</Empty>
      ) : (
        <table className="w-full text-sm">
          <thead className="text-xs text-muted border-b border-line">
            <tr>
              <th className={th}>Group</th>
              <th className={th}>Role</th>
              <th className={th}>Identity provider</th>
              <th className={th}>Actions</th>
            </tr>
          </thead>
          <tbody>
            {visible.map((m) => (
              <tr key={m.mapping_id} className="border-b border-line last:border-0">
                <td className={`${td} font-mono text-xs`}>{m.group}</td>
                <td className={td}>
                  <Badge tone="accent">{m.role.replace("_", " ")}</Badge>
                </td>
                <td className={`${td} text-xs text-muted`}>{m.issuer}</td>
                <td className={`${td} text-right`}>
                  {manage && (
                    <IconButton
                      icon={Trash2}
                      danger
                      label={`Remove the mapping of ${m.group}`}
                      tip="Remove this mapping"
                      onClick={() => setRemoving(m)}
                    />
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <Pagination total={rows?.length ?? 0} page={pager.page} size={pager.size} onPage={pager.setPage} onSize={pager.setSize} />
      {removing && (
        <ConfirmDialog
          title="Remove this group mapping?"
          subtitle={org.name}
          action="Remove mapping"
          icon={Trash2}
          onClose={() => setRemoving(null)}
          onConfirm={() =>
            access.removeMapping(org.org_id, removing.mapping_id).then(() => {
              setRemoving(null);
              load();
            })
          }
        >
          <p>
            Everybody who has the role <b>{removing.role.replace("_", " ")}</b> only through the group <code>{removing.group}</code> loses
            it at their next sign-in. The group itself stays in the identity provider.
          </p>
          {removing.role === "org_admin" && rows?.filter((m) => m.role === "org_admin").length === 1 && (
            <p>
              <b>This is the only group that makes administrators here.</b> Unless somebody has the role by name, {org.name} is left without
              one, and only a platform administrator can change that.
            </p>
          )}
        </ConfirmDialog>
      )}
    </Card>
  );
}
