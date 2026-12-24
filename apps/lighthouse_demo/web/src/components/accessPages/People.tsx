import {
  AlertTriangle,
  ArrowRightLeft,
  Ban,
  FileUp,
  Loader2,
  Mail,
  Pencil,
  RotateCcw,
  Search,
  Trash2,
  UserPlus,
  Users,
} from "lucide-react";
import { useEffect, useState } from "react";
import { access, Org, Person, RoleInfo } from "../../api";
import { announce } from "../a11y";
import { useAccess } from "../Access";
import { ConfirmDialog } from "../Confirm";
import { Card } from "../Page";
import { PeopleImport } from "../PeopleImport";
import { PersonMove } from "../PersonMove";
import { Badge, btn, Empty, ErrorNotice, IconButton, Pagination, Stat, StatusFilter, usePageState } from "../ui";
import { th, td, ROLE_NAME, SUPERADMINS_ONLY, STATUS_TONE, nameOf, when, RoleBadges } from "./shared";
import { PersonDialog } from "./PersonDialog";
import { usePeople } from "./useAccessData";

export function People({ org, roles, me }: { org: Org; roles: RoleInfo[]; me?: string }) {
  const { can } = useAccess();
  const [q, setQ] = useState("");
  const [query, setQuery] = useState("");
  const [status, setStatus] = useState("all");
  const pager = usePageState([org.org_id, query, status]);
  const { data, error, load } = usePeople(org, pager, query, status);
  const [editing, setEditing] = useState<Person | "new" | null>(null);
  const [importing, setImporting] = useState(false);
  const [firstAdmin, setFirstAdmin] = useState(false);
  const [suspending, setSuspending] = useState<Person | null>(null);
  const [reactivating, setReactivating] = useState<Person | null>(null);
  const [removing, setRemoving] = useState<Person | null>(null);
  const [moving, setMoving] = useState<Person | null>(null);
  const moves = can("access.grant.any"); // UM4: superadmins move people (the API checks it again)
  useEffect(() => {
    const t = setTimeout(() => setQuery(q.trim()), 300);
    return () => clearTimeout(t);
  }, [q]);
  const manage = data?.manage ?? null;
  const edits = manage === "org_admin" || manage === "org_without_admin";
  const suspends = edits || manage === "suspend";
  const rows = data?.people ?? null;
  return (
    <div className="space-y-3">
      <div className="grid grid-cols-3 gap-3">
        <Stat icon={Users} label="People" value={data?.counts.people ?? "–"} note={org.name} />
        <Stat
          icon={Mail}
          label="Invited"
          value={data?.counts.invited ?? "–"}
          note="Not signed in yet"
          tone={data?.counts.invited ? "accent" : undefined}
        />
        <Stat
          icon={Ban}
          label="Suspended"
          value={data?.counts.suspended ?? "–"}
          note="Cannot sign in"
          tone={data?.counts.suspended ? "warn" : undefined}
        />
      </div>
      {data && !data.has_org_admin && manage === "org_without_admin" && (
        <div
          role="status"
          className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-warn/40 bg-warn/10 px-3 py-2 text-sm"
        >
          <span className="inline-flex items-center gap-2">
            <AlertTriangle size={14} className="text-warn" aria-hidden /> {org.name} has no active org admin, so platform administrators
            manage its people.
          </span>
          <button
            onClick={() => {
              setFirstAdmin(true);
              setEditing("new");
            }}
            className={btn.primary}
          >
            <UserPlus size={14} /> Add org admin
          </button>
        </div>
      )}
      <Card>
        <div className="flex flex-wrap items-center justify-between gap-3 px-3 py-2 border-b border-line">
          <div className="flex flex-wrap items-center gap-2">
            <label className="relative">
              <span className="sr-only">Search people by name or e-mail</span>
              <Search size={14} className="absolute left-2.5 top-1/2 -translate-y-1/2 text-muted" aria-hidden />
              <input
                value={q}
                onChange={(e) => setQ(e.target.value)}
                maxLength={100}
                placeholder="Search name or e-mail"
                className="w-64 rounded-lg border border-line bg-bg pl-8 pr-3 py-1.5 text-sm"
              />
            </label>
            <StatusFilter fallback={["all", "active", "invited", "suspended"]} value={status} onChange={setStatus} />
          </div>
          {edits && (
            <span className="inline-flex items-center gap-2">
              <button onClick={() => setImporting(true)} className={btn.secondary}>
                <FileUp size={14} /> Add people from a file
              </button>
              <button
                onClick={() => {
                  setFirstAdmin(false);
                  setEditing("new");
                }}
                className={btn.primary}
              >
                <UserPlus size={14} /> Add person
              </button>
            </span>
          )}
        </div>
        <ErrorNotice error={error} className="m-3" compact />
        {rows === null ? (
          <div className="p-6 grid place-items-center text-muted">
            <Loader2 size={16} className="animate-spin" />
          </div>
        ) : rows.length === 0 ? (
          <Empty>{query || status !== "all" ? "Nobody matches." : "No people yet."}</Empty>
        ) : (
          <table className="w-full text-sm">
            <thead className="text-xs text-muted border-b border-line">
              <tr>
                <th className={th}>Name</th>
                <th className={th}>E-mail</th>
                <th className={th}>Roles</th>
                <th className={th}>Status</th>
                <th className={th}>Last sign-in</th>
                <th className={th}>Actions</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((p) => {
                const mine = p.principal_id === me;
                const name = nameOf(p);
                // X-58: the API refuses these changes on a person with a platform role unless the caller is a superadmin
                const superadminsOnly = p.managed_by_superadmins && !can("access.grant.any") ? SUPERADMINS_ONLY : null;
                return (
                  <tr key={p.principal_id} className="border-b border-line last:border-0">
                    <td className={td}>
                      {p.display_name || "–"}
                      {p.kind === "service" && (
                        <span className="ml-2">
                          <Badge>service</Badge>
                        </span>
                      )}
                      {mine && (
                        <span className="ml-2">
                          <Badge>you</Badge>
                        </span>
                      )}
                    </td>
                    <td className={`${td} text-muted`}>{p.email ?? "–"}</td>
                    <td className={td}>
                      <RoleBadges person={p} />
                    </td>
                    <td className={td}>
                      <Badge tone={STATUS_TONE[p.status] ?? "muted"}>{p.status}</Badge>
                    </td>
                    <td className={`${td} text-xs text-muted whitespace-nowrap`}>{when(p.last_sign_in_at)}</td>
                    <td className={`${td} text-right`}>
                      <span className="inline-flex items-center gap-1">
                        {edits && (
                          <IconButton
                            icon={Pencil}
                            label={`Edit ${name}`}
                            tip="Edit name and roles"
                            blocked={(mine && !can("access.override") ? "Nobody changes their own roles." : null) ?? superadminsOnly}
                            onClick={() => setEditing(p)}
                          />
                        )}
                        {suspends &&
                          (p.status === "suspended" ? (
                            edits && (
                              <IconButton
                                icon={RotateCcw}
                                label={`Reactivate ${name}`}
                                tip="Reactivate this person"
                                blocked={(mine ? "Nobody reactivates themselves." : null) ?? superadminsOnly}
                                onClick={() => setReactivating(p)}
                              />
                            )
                          ) : (
                            <IconButton
                              icon={Ban}
                              danger
                              label={`Suspend ${name}`}
                              tip="Suspend this person"
                              blocked={(mine ? "Nobody suspends themselves." : null) ?? superadminsOnly}
                              onClick={() => setSuspending(p)}
                            />
                          ))}
                        {moves && p.kind === "user" && p.status === "active" && (
                          <IconButton
                            icon={ArrowRightLeft}
                            label={`Move ${name} to another organization`}
                            tip="Move to another organization"
                            blocked={mine ? "Nobody moves themselves." : null}
                            onClick={() => setMoving(p)}
                          />
                        )}
                        {edits && p.status === "invited" && (
                          <IconButton
                            icon={Trash2}
                            danger
                            label={`Remove ${name}`}
                            tip="Remove: they never signed in"
                            blocked={superadminsOnly}
                            onClick={() => setRemoving(p)}
                          />
                        )}
                      </span>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
        <Pagination total={data?.total ?? 0} page={pager.page} size={pager.size} onPage={pager.setPage} onSize={pager.setSize} />
      </Card>
      {importing && (
        <PeopleImport
          org={org}
          roles={roles}
          onClose={() => setImporting(false)}
          onDone={(text) => {
            setImporting(false);
            announce(text);
            load();
          }}
        />
      )}
      {editing && (
        <PersonDialog
          org={org}
          roles={roles}
          person={editing === "new" ? null : editing}
          preset={firstAdmin ? ["org_admin"] : undefined}
          onClose={() => setEditing(null)}
          onDone={(text) => {
            setEditing(null);
            announce(text);
            load();
          }}
        />
      )}
      {suspending && (
        <ConfirmDialog
          title={`Suspend ${nameOf(suspending)}?`}
          subtitle={org.name}
          action="Suspend person"
          icon={Ban}
          check={() => access.personImpact(org.org_id, suspending.principal_id, "suspend")}
          onClose={() => setSuspending(null)}
          onConfirm={() =>
            access.setPersonStatus(org.org_id, suspending.principal_id, "suspended").then(() => {
              setSuspending(null);
              announce(`${nameOf(suspending)} suspended`);
              load();
            })
          }
        >
          <p>
            <b>{nameOf(suspending)}</b> cannot sign in from now on. Nothing is deleted, and you can reactivate them at any time.
          </p>
        </ConfirmDialog>
      )}
      {reactivating && (
        <ConfirmDialog
          title={`Reactivate ${nameOf(reactivating)}?`}
          subtitle={org.name}
          action="Reactivate person"
          icon={RotateCcw}
          onClose={() => setReactivating(null)}
          onConfirm={() =>
            access.setPersonStatus(org.org_id, reactivating.principal_id, "active").then(() => {
              setReactivating(null);
              announce(`${nameOf(reactivating)} reactivated`);
              load();
            })
          }
        >
          <p>
            <b>{nameOf(reactivating)}</b> can sign in again, with the roles they had.
          </p>
        </ConfirmDialog>
      )}
      {moving && (
        <PersonMove
          person={moving}
          name={nameOf(moving)}
          roles={roles}
          roleName={ROLE_NAME}
          onClose={() => setMoving(null)}
          onDone={(text) => {
            setMoving(null);
            announce(text);
            load();
          }}
        />
      )}
      {removing && (
        <ConfirmDialog
          title={`Remove ${nameOf(removing)}?`}
          subtitle={org.name}
          action="Remove person"
          icon={Trash2}
          check={() => access.personImpact(org.org_id, removing.principal_id, "remove")}
          onClose={() => setRemoving(null)}
          onConfirm={() =>
            access.removePerson(org.org_id, removing.principal_id).then(() => {
              setRemoving(null);
              announce(`${nameOf(removing)} removed`);
              load();
            })
          }
        >
          <p>
            <b>{nameOf(removing)}</b> never signed in. Removing them ends the invitation; you can add them again later.
          </p>
        </ConfirmDialog>
      )}
    </div>
  );
}
