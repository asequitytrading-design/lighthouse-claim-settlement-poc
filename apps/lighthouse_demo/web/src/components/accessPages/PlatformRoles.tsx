import { Loader2, Trash2, UserPlus } from "lucide-react";
import { useId, useState } from "react";
import { access, Person } from "../../api";
import { announce } from "../a11y";
import { ConfirmDialog } from "../Confirm";
import { Card } from "../Page";
import { Badge, btn, Empty, ErrorNotice, IconButton, Modal, Pagination, usePageState } from "../ui";
import { th, td, ROLE_NAME, STATUS_TONE, nameOf, when } from "./shared";
import { EMAIL } from "./PersonDialog";
import { usePlatformPeople } from "./useAccessData";

const PLATFORM_ROLES = ["superadmin", "auditor"];

/** Superadmins and auditors (UM2): only superadmins see this tab, add people to it and remove a platform role. */
export function PlatformRoles({ me }: { me?: string }) {
  const pager = usePageState([]);
  const { rows, total, error, load } = usePlatformPeople(pager);
  const [adding, setAdding] = useState(false);
  const [revoking, setRevoking] = useState<{ person: Person; binding_id: string; role: string } | null>(null);
  return (
    <Card>
      <div className="flex items-center justify-between gap-3 px-3 py-2 border-b border-line">
        <div className="text-sm text-muted">Superadmins run every organization; auditors read every organization's audit.</div>
        <button onClick={() => setAdding(true)} className={btn.primary}>
          <UserPlus size={14} /> Add superadmin or auditor
        </button>
      </div>
      <ErrorNotice error={error} className="m-3" compact />
      {rows === null ? (
        <div className="p-6 grid place-items-center text-muted">
          <Loader2 size={16} className="animate-spin" />
        </div>
      ) : rows.length === 0 ? (
        <Empty>No platform roles yet.</Empty>
      ) : (
        <table className="w-full text-sm">
          <thead className="text-xs text-muted border-b border-line">
            <tr>
              <th className={th}>Name</th>
              <th className={th}>E-mail</th>
              <th className={th}>Platform role</th>
              <th className={th}>Status</th>
              <th className={th}>Last sign-in</th>
              <th className={th}>Actions</th>
            </tr>
          </thead>
          <tbody>
            {rows.flatMap((p) =>
              p.roles.map((r) => (
                <tr key={r.binding_id} className="border-b border-line last:border-0">
                  <td className={td}>
                    {p.display_name || "–"}
                    {p.principal_id === me && (
                      <span className="ml-2">
                        <Badge>you</Badge>
                      </span>
                    )}
                  </td>
                  <td className={`${td} text-muted`}>{p.email ?? "–"}</td>
                  <td className={td}>
                    <Badge tone={r.source === "idp_group" ? "muted" : "accent"}>
                      {ROLE_NAME(r.role)}
                      {r.source === "idp_group" ? " (group)" : ""}
                    </Badge>
                  </td>
                  <td className={td}>
                    <Badge tone={STATUS_TONE[p.status] ?? "muted"}>{p.status}</Badge>
                  </td>
                  <td className={`${td} text-xs text-muted whitespace-nowrap`}>{when(p.last_sign_in_at)}</td>
                  <td className={`${td} text-right`}>
                    {r.source !== "idp_group" && (
                      <IconButton
                        icon={Trash2}
                        danger
                        label={`Revoke the role ${ROLE_NAME(r.role)} of ${nameOf(p)}`}
                        tip="Revoke this role"
                        blocked={p.principal_id === me ? "Nobody changes their own roles." : null}
                        onClick={() => setRevoking({ person: p, binding_id: r.binding_id, role: r.role })}
                      />
                    )}
                  </td>
                </tr>
              )),
            )}
          </tbody>
        </table>
      )}
      <Pagination total={total} page={pager.page} size={pager.size} onPage={pager.setPage} onSize={pager.setSize} />
      {revoking && (
        <ConfirmDialog
          title="Revoke this platform role?"
          subtitle="Platform roles"
          action="Revoke role"
          icon={Trash2}
          check={() => access.bindingImpact(revoking.binding_id)}
          onClose={() => setRevoking(null)}
          onConfirm={() =>
            access.revoke(revoking.binding_id).then(() => {
              setRevoking(null);
              announce("Role revoked");
              load();
            })
          }
        >
          <p>
            <b>{nameOf(revoking.person)}</b> loses the role <b>{ROLE_NAME(revoking.role)}</b> at once. Their organization and its roles
            stay.
          </p>
        </ConfirmDialog>
      )}
      {adding && (
        <PlatformPersonDialog
          onClose={() => setAdding(false)}
          onDone={(text) => {
            setAdding(false);
            announce(text);
            load();
          }}
        />
      )}
    </Card>
  );
}

function PlatformPersonDialog({ onClose, onDone }: { onClose: () => void; onDone: (text: string) => void }) {
  const ids = { email: useId(), name: useId(), hint: useId() };
  const [email, setEmail] = useState("");
  const [name, setName] = useState("");
  const [role, setRole] = useState("auditor");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const save = async () => {
    setBusy(true);
    setError(null);
    try {
      await access.addPlatformPerson(email.trim(), name.trim(), role);
      onDone(`${name.trim()} is ${ROLE_NAME(role)} now`);
    } catch (e) {
      setError(e);
      setBusy(false);
    }
  };
  return (
    <Modal
      title="Add superadmin or auditor"
      subtitle="A new person joins Platform Team. Only superadmins give these roles."
      onClose={onClose}
      footer={
        <>
          <button onClick={onClose} className={btn.secondary}>
            Cancel
          </button>
          <button onClick={save} disabled={busy || !EMAIL.test(email.trim()) || !name.trim()} className={btn.primary}>
            {busy ? <Loader2 size={14} className="animate-spin" /> : <UserPlus size={14} />} Add person
          </button>
        </>
      }
    >
      <div className="space-y-3 text-sm">
        <div>
          <label htmlFor={ids.email} className="block">
            E-mail
          </label>
          <input
            id={ids.email}
            type="email"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            maxLength={254}
            autoComplete="off"
            aria-describedby={ids.hint}
            placeholder="name@example.com"
            className="mt-1 w-full rounded-lg border border-line bg-bg px-3 py-1.5"
          />
          <p id={ids.hint} className="text-xs text-muted mt-1">
            The address they sign in with. Someone who already has an account keeps their organization.
          </p>
        </div>
        <div>
          <label htmlFor={ids.name} className="block">
            Name
          </label>
          <input
            id={ids.name}
            value={name}
            onChange={(e) => setName(e.target.value)}
            maxLength={100}
            className="mt-1 w-full rounded-lg border border-line bg-bg px-3 py-1.5"
          />
        </div>
        <fieldset>
          <legend>Platform role</legend>
          {PLATFORM_ROLES.map((r) => (
            <label key={r} className="flex items-center gap-2 px-2 py-1">
              <input type="radio" name="platform-role" checked={role === r} onChange={() => setRole(r)} /> {ROLE_NAME(r)}
            </label>
          ))}
        </fieldset>
        <ErrorNotice error={error} compact />
      </div>
    </Modal>
  );
}
