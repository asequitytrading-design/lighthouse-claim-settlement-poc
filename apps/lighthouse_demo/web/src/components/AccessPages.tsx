// Access & roles and Organizations (ADR-028, item AC6). Members, group mappings and the audit of the
// active organization, and its settings (self-approval, AC13); organizations for platform administrators. Lists page on the server; every change
// goes through the API's rules (nobody changes their own roles, every org keeps an admin).
import { Ban, Building2, Loader2, Pencil, Plus, RotateCcw, ShieldCheck, Trash2, UserPlus } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { access, AuditEvent, Mapping, Member, Org, RoleInfo } from "../api";
import { useAccess } from "./Access";
import { ConfirmDialog } from "./Confirm";
import Page, { Card } from "./Page";
import { Badge, btn, Empty, ErrorNotice, IconButton, Modal, Pagination, Tabs, usePageState } from "./ui";

const th = "text-left font-medium px-3 py-2";
const td = "px-3 py-2 align-top";

const DEFAULT_ORG_ID = "agenticplatform";
const DEFAULT_ORG_LOCKED = "Platform Team comes with the platform, so it cannot be renamed or suspended.";

function NotSignedIn() {
  return (
    <Page title="Access & roles" subtitle="Who can do what in each organization">
      <Card className="p-6 text-sm text-muted">
        Access control is not active for this session. <a className={btn.link} href="/signin">Sign in</a> to see your organization's members and roles.
      </Card>
    </Page>
  );
}

export function AccessPage() {
  const { me, can, refresh } = useAccess();
  const [renaming, setRenaming] = useState(false);
  const [tab, setTab] = useState<"members" | "groups" | "settings" | "audit">("members");
  const [roles, setRoles] = useState<RoleInfo[]>([]);
  useEffect(() => { if (me?.signed_in) access.roles().then(setRoles).catch(() => setRoles([])); }, [me?.signed_in]);
  if (!me?.signed_in || !me.active_org) return <NotSignedIn />;
  const org = me.active_org;
  const orgRoles = roles.filter((r) => r.scope === "org");
  return (
    <Page title="Access & roles" subtitle={org.name}
          actions={can("org.rename") ? <IconButton icon={Pencil} label={`Rename ${org.name}`} tip="Rename this organization" blocked={org.org_id === DEFAULT_ORG_ID ? DEFAULT_ORG_LOCKED : null}
                                                   disabled={org.org_id === DEFAULT_ORG_ID} onClick={() => setRenaming(true)} /> : undefined}>
      {renaming && <RenameOrg org={org} onClose={() => setRenaming(false)} onDone={() => { setRenaming(false); refresh(); }} />}
      <Tabs tabs={[{ id: "members", label: "Members" }, { id: "groups", label: "Identity-provider groups" },
                   { id: "settings" as const, label: "Settings" },
                   ...(can("access.audit.view") ? [{ id: "audit" as const, label: "Audit" }] : [])]} value={tab} onChange={setTab} />
      {tab === "members" && <Members org={org} roles={orgRoles} manage={can("org.member.manage")} me={me.principal?.principal_id} />}
      {tab === "groups" && <Groups org={org} roles={orgRoles} manage={can("org.member.manage")} />}
      {tab === "settings" && <Settings org={org} manage={can("org.settings.manage")} />}
      {tab === "audit" && <Audit org={org} />}
      <RoleGuide roles={roles} />
    </Page>
  );
}

function Members({ org, roles, manage, me }: { org: Org; roles: RoleInfo[]; manage: boolean; me?: string }) {
  const pager = usePageState([org.org_id]);
  const [rows, setRows] = useState<Member[] | null>(null);
  const [total, setTotal] = useState(0);
  const [error, setError] = useState<unknown>(null);
  const [adding, setAdding] = useState(false);
  const load = useCallback(() => {
    setError(null);
    access.members(org.org_id, pager.size, pager.offset).then((r) => { setRows(r.members); setTotal(r.total); }).catch((e) => { setError(e); setRows([]); });
  }, [org.org_id, pager.size, pager.offset]);
  useEffect(load, [load]);
  const [revoking, setRevoking] = useState<Member | null>(null);
  return (
    <Card>
      <div className="flex items-center justify-between gap-3 px-3 py-2 border-b border-line">
        <div className="text-sm text-muted">People and services with a role in {org.name}. Roles from identity-provider groups follow the groups at each sign-in.</div>
        {manage && <button onClick={() => setAdding(true)} className={btn.primary}><UserPlus size={14} /> Add member</button>}
      </div>
      <ErrorNotice error={error} className="m-3" compact />
      {rows === null ? <div className="p-6 grid place-items-center text-muted"><Loader2 size={16} className="animate-spin" /></div>
        : rows.length === 0 ? <Empty>No members yet.</Empty> : (
        <table className="w-full text-sm">
          <thead className="text-xs text-muted border-b border-line"><tr><th className={th}>Name</th><th className={th}>Role</th><th className={th}>From</th><th className={th}>Status</th><th className={th}><span className="sr-only">Actions</span></th></tr></thead>
          <tbody>
            {rows.map((m) => (
              <tr key={m.binding_id} className="border-b border-line last:border-0">
                <td className={td}><div>{m.display_name || m.email || m.principal_id}</div>{m.email && m.display_name && <div className="text-xs text-muted">{m.email}</div>}
                  {m.kind === "service" && <Badge>service</Badge>}</td>
                <td className={td}><Badge tone="accent">{m.role.replace("_", " ")}</Badge></td>
                <td className={td}>{m.source === "idp_group" ? "Identity-provider group" : m.source === "bootstrap" ? "First administrator" : "Granted"}</td>
                <td className={td}>{m.principal_status === "active" ? <Badge tone="ok">active</Badge> : <Badge tone="warn">{m.principal_status ?? "unknown"}</Badge>}</td>
                <td className={`${td} text-right`}>
                  {manage && m.source !== "idp_group" && m.principal_id !== me &&
                    <IconButton icon={Trash2} danger label={`Revoke the role ${m.role.replace("_", " ")} of ${m.display_name || m.email || m.principal_id}`} tip="Revoke this role" onClick={() => setRevoking(m)} />}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <Pagination total={total} page={pager.page} size={pager.size} onPage={pager.setPage} onSize={pager.setSize} />
      {revoking && (
        <ConfirmDialog title="Revoke this role?" subtitle={org.name} action="Revoke role" icon={Trash2} check={() => access.bindingImpact(revoking.binding_id)} onClose={() => setRevoking(null)}
                       onConfirm={() => access.revoke(revoking.binding_id).then(() => { setRevoking(null); load(); })}>
          <p><b>{revoking.display_name || revoking.email || revoking.principal_id}</b> loses the role <b>{revoking.role.replace("_", " ")}</b> at once. You can give it again with Add member.</p>
        </ConfirmDialog>)}
      {adding && <AddMember org={org} roles={roles} onClose={() => setAdding(false)} onDone={() => { setAdding(false); load(); }} />}
    </Card>
  );
}

function AddMember({ org, roles, onClose, onDone }: { org: Org; roles: RoleInfo[]; onClose: () => void; onDone: () => void }) {
  const [email, setEmail] = useState("");
  const [role, setRole] = useState("viewer");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const save = async () => {
    setBusy(true); setError(null);
    try { await access.grant(org.org_id, email.trim(), role); onDone(); } catch (e) { setError(e); setBusy(false); }
  };
  return (
    <Modal title="Add member" subtitle={`Give a person a role in ${org.name}. They appear here after their first sign-in.`} onClose={onClose}
           footer={<><button onClick={onClose} className={btn.secondary}>Cancel</button>
                     <button onClick={save} disabled={busy || !email.includes("@")} className={btn.primary}>{busy ? <Loader2 size={14} className="animate-spin" /> : <UserPlus size={14} />} Add member</button></>}>
      <div className="space-y-3 text-sm">
        <label className="block">E-mail<input value={email} onChange={(e) => setEmail(e.target.value)} className="mt-1 w-full rounded-lg border border-line bg-bg px-3 py-1.5" placeholder="name@example.com" /></label>
        <label className="block">Role<select value={role} onChange={(e) => setRole(e.target.value)} className="mt-1 w-full rounded-lg border border-line bg-bg px-3 py-1.5">
          {roles.map((r) => <option key={r.name} value={r.name}>{r.name.replace("_", " ")}: {r.description}</option>)}
        </select></label>
        <ErrorNotice error={error} compact />
      </div>
    </Modal>
  );
}

function Groups({ org, roles, manage }: { org: Org; roles: RoleInfo[]; manage: boolean }) {
  const [rows, setRows] = useState<Mapping[] | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [group, setGroup] = useState("");
  const [role, setRole] = useState("viewer");
  const load = useCallback(() => { access.mappings(org.org_id).then(setRows).catch((e) => { setError(e); setRows([]); }); }, [org.org_id]);
  useEffect(load, [load]);
  const pager = usePageState([org.org_id, rows?.length]);
  const visible = (rows ?? []).slice(pager.offset, pager.offset + pager.size);
  const add = async () => {
    setError(null);
    try { await access.addMapping(org.org_id, group.trim(), role); setGroup(""); load(); } catch (e) { setError(e); }
  };
  const [removing, setRemoving] = useState<Mapping | null>(null);
  return (
    <Card>
      <div className="px-3 py-2 border-b border-line text-sm text-muted">Members of these identity-provider groups get the role in {org.name} when they sign in, and lose it when they leave the group.</div>
      <ErrorNotice error={error} className="m-3" compact />
      {manage && (
        <div className="flex flex-wrap items-end gap-2 px-3 py-3 border-b border-line text-sm">
          <label className="flex-1 min-w-[200px]">Group<input value={group} onChange={(e) => setGroup(e.target.value)} className="mt-1 w-full rounded-lg border border-line bg-bg px-3 py-1.5" placeholder="Group name in the identity provider" /></label>
          <label>Role<select value={role} onChange={(e) => setRole(e.target.value)} className="mt-1 block rounded-lg border border-line bg-bg px-3 py-1.5">
            {roles.map((r) => <option key={r.name} value={r.name}>{r.name.replace("_", " ")}</option>)}
          </select></label>
          <button onClick={add} disabled={!group.trim()} className={btn.primary}><Plus size={14} /> Map group</button>
        </div>
      )}
      {rows === null ? <div className="p-6 grid place-items-center text-muted"><Loader2 size={16} className="animate-spin" /></div>
        : rows.length === 0 ? <Empty>No groups are mapped to {org.name} yet.</Empty> : (
        <table className="w-full text-sm">
          <thead className="text-xs text-muted border-b border-line"><tr><th className={th}>Group</th><th className={th}>Role</th><th className={th}>Identity provider</th><th className={th}><span className="sr-only">Actions</span></th></tr></thead>
          <tbody>
            {visible.map((m) => (
              <tr key={m.mapping_id} className="border-b border-line last:border-0">
                <td className={`${td} font-mono text-xs`}>{m.group}</td>
                <td className={td}><Badge tone="accent">{m.role.replace("_", " ")}</Badge></td>
                <td className={`${td} text-xs text-muted`}>{m.issuer}</td>
                <td className={`${td} text-right`}>{manage && <IconButton icon={Trash2} danger label={`Remove the mapping of ${m.group}`} tip="Remove this mapping" onClick={() => setRemoving(m)} />}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <Pagination total={rows?.length ?? 0} page={pager.page} size={pager.size} onPage={pager.setPage} onSize={pager.setSize} />
      {removing && (
        <ConfirmDialog title="Remove this group mapping?" subtitle={org.name} action="Remove mapping" icon={Trash2} onClose={() => setRemoving(null)}
                       onConfirm={() => access.removeMapping(org.org_id, removing.mapping_id).then(() => { setRemoving(null); load(); })}>
          <p>Everybody who has the role <b>{removing.role.replace("_", " ")}</b> only through the group <code>{removing.group}</code> loses it at their next sign-in. The group itself stays in the identity provider.</p>
          {removing.role === "org_admin" && rows?.filter((m) => m.role === "org_admin").length === 1 && (
            <p><b>This is the only group that makes administrators here.</b> Unless somebody has the role by name, {org.name} is left without one, and only a platform administrator can change that.</p>)}
        </ConfirmDialog>)}
    </Card>
  );
}

function Audit({ org }: { org: Org }) {
  const pager = usePageState([org.org_id]);
  const [rows, setRows] = useState<AuditEvent[] | null>(null);
  const [total, setTotal] = useState(0);
  const [error, setError] = useState<unknown>(null);
  useEffect(() => {
    access.audit(pager.size, pager.offset, org.org_id).then((r) => { setRows(r.events); setTotal(r.total); }).catch((e) => { setError(e); setRows([]); });
  }, [org.org_id, pager.size, pager.offset]);
  const tone = (o: string) => (o === "allow" ? "ok" : o === "would_deny" ? "warn" : "bad");
  return (
    <Card>
      <div className="px-3 py-2 border-b border-line text-sm text-muted">Sign-ins, role changes and refused actions in {org.name}, newest first. No prompt or response text is kept here.</div>
      <ErrorNotice error={error} className="m-3" compact />
      {rows === null ? <div className="p-6 grid place-items-center text-muted"><Loader2 size={16} className="animate-spin" /></div>
        : rows.length === 0 ? <Empty>No access events yet.</Empty> : (
        <table className="w-full text-sm">
          <thead className="text-xs text-muted border-b border-line"><tr><th className={th}>When</th><th className={th}>Action</th><th className={th}>Outcome</th><th className={th}>Reason</th><th className={th}>Target</th></tr></thead>
          <tbody>
            {rows.map((e) => (
              <tr key={e.event_id} className="border-b border-line last:border-0">
                <td className={`${td} text-xs text-muted whitespace-nowrap`}>{e.occurred_at?.replace("T", " ").slice(0, 19)}</td>
                <td className={`${td} font-mono text-xs`}>{e.action}</td>
                <td className={td}><Badge tone={tone(e.outcome)}>{e.outcome.replace("_", " ")}</Badge></td>
                <td className={`${td} text-xs`}>{e.reason ?? ""}</td>
                <td className={`${td} text-xs text-muted`}>{e.target_type ? `${e.target_type}${e.target_id ? ` ${e.target_id}` : ""}` : ""}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <Pagination total={total} page={pager.page} size={pager.size} onPage={pager.setPage} onSize={pager.setSize} />
    </Card>
  );
}

// Organization settings (AC13, ADR-029): may the author of a prompt version approve and publish it?
const SELF_APPROVAL = [
  { value: "allowed" as const, label: "Allowed", text: "The author of a version may approve and publish it. The decision is recorded as self-approved and marked on Review & Publish. Suits experiments and small teams." },
  { value: "blocked" as const, label: "Another person approves", text: "A developer, reviewer or org admin other than the author approves and publishes. Use it for work heading to production." },
];

function Settings({ org, manage }: { org: Org; manage: boolean }) {
  const { refresh } = useAccess();
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const current = org.self_approval ?? "allowed";
  const choose = async (value: "allowed" | "blocked") => {
    if (value === current) return;
    setSaving(true); setError(null);
    try { await access.setSelfApproval(org.org_id, value); await refresh(); } catch (e) { setError(e); } finally { setSaving(false); }
  };
  return (
    <Card className="p-4 space-y-3">
      <div>
        <div className="text-sm font-medium">Self-approval of prompt versions</div>
        <div className="text-xs text-muted">May authors approve their own prompt versions?{!manage && " Only an org admin changes this."}</div>
      </div>
      <ErrorNotice error={error} compact />
      <div className="grid md:grid-cols-2 gap-2">
        {SELF_APPROVAL.map((o) => (
          <label key={o.value} className={`rounded-lg border p-3 text-sm flex gap-2 ${current === o.value ? "border-accent bg-accent/5" : "border-line"} ${manage && !saving ? "cursor-pointer hover:bg-sunken" : "opacity-80"}`}>
            <input type="radio" name="self-approval" className="mt-1" checked={current === o.value} disabled={!manage || saving}
                   onChange={() => choose(o.value)} />
            <span><span className="font-medium">{o.label}</span>{current === o.value && <span className="ml-2"><Badge tone="accent">current</Badge></span>}
              <span className="block text-xs text-muted mt-0.5">{o.text}</span></span>
          </label>
        ))}
      </div>
      {saving && <div className="text-xs text-muted"><Loader2 size={12} className="inline animate-spin mr-1" />Saving…</div>}
    </Card>
  );
}

// Roles as tables (X-13): who each role is for, then what each role can do. Built from the role
// catalogue the API returns (config/access/roles.yaml), so the tables always match what is enforced.
const ROLE_LABEL: Record<string, string> = { superadmin: "Superadmin", auditor: "Auditor", org_admin: "Org admin",
  developer: "Developer", reviewer: "Reviewer", viewer: "Viewer" };
const CAPABILITIES: { label: string; permission: string; note?: string }[] = [
  { label: "Create, suspend and reactivate organizations", permission: "org.create" },
  { label: "Add members, grant roles, map identity-provider groups", permission: "org.member.manage" },
  { label: "Organization settings (self-approval)", permission: "org.settings.manage" },
  { label: "Create use cases, prompts, golden datasets and agents", permission: "prompt.create" },
  { label: "Change prompts, golden datasets, prompt scorers and agents", permission: "prompt.edit" },
  { label: "Label experiments and assign them to an organization", permission: "usecase.experiment.assign",
    note: "Organization admins: only those of Platform Team." },
  { label: "Approve, reject and retire prompt scorer versions", permission: "scorer.version.approve",
    note: "After the prompt scorer passed its own examples; the same self-approval setting applies." },
  { label: "Run evaluations and the Playground", permission: "eval.run" },
  { label: "Chat with agents", permission: "agent.invoke" },
  { label: "Approve, reject and publish prompt versions", permission: "prompt.version.approve",
    note: "Approving one's own version depends on the organization's self-approval setting." },
  { label: "Share prompts", permission: "prompt.share", note: "Inside the organization as Can view or Can edit, outside as Can view only." },
  { label: "Give a prompt another owner", permission: "prompt.owner.assign" },
  { label: "See every prompt of the organization", permission: "prompt.view.all", note: "Everyone else sees the prompts they own and the ones shared with them." },
  { label: "Open the Prompt Registry, use cases, golden datasets and dashboards", permission: "registry.view" },
  { label: "Read the access audit", permission: "access.audit.view" },
  { label: "Open error details behind a notice", permission: "error.details.view" },
];

function RoleGuide({ roles }: { roles: RoleInfo[] }) {
  if (!roles.length) return null;
  const cell = (r: RoleInfo, permission: string) =>
    r.permissions?.includes(permission) ? <span className="text-ok font-medium" title="Yes">✓</span>
      : r.own_permissions?.includes(permission) ? <span className="text-xs text-muted">own and shared</span>
      : <span className="text-muted">–</span>;
  return (
    <div className="mt-6 space-y-4">
      <Card>
        <div className="px-4 pt-3 pb-2 flex items-center gap-2 text-sm font-medium"><ShieldCheck size={14} className="text-accent" /> Roles</div>
        <table className="w-full text-sm">
          <thead className="text-xs text-muted border-y border-line"><tr><th className={th}>Role</th><th className={th}>Applies to</th><th className={th}>Who it is for</th></tr></thead>
          <tbody>
            {roles.map((r) => (
              <tr key={r.name} className="border-b border-line last:border-0">
                <td className={`${td} font-medium whitespace-nowrap`}>{ROLE_LABEL[r.name] ?? r.name}</td>
                <td className={td}><Badge tone={r.scope === "platform" ? "accent" : "muted"}>{r.scope === "platform" ? "every organization" : "one organization"}</Badge></td>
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
            <thead className="text-xs text-muted border-y border-line"><tr><th className={th}>Action</th>
              {roles.map((r) => <th key={r.name} className={`${th} text-center whitespace-nowrap`}>{ROLE_LABEL[r.name] ?? r.name}</th>)}</tr></thead>
            <tbody>
              {CAPABILITIES.map((c) => (
                <tr key={c.permission} className="border-b border-line last:border-0">
                  <td className={td}>{c.label}{c.note && <div className="text-xs text-muted">{c.note}</div>}</td>
                  {roles.map((r) => <td key={r.name} className={`${td} text-center`}>{cell(r, c.permission)}</td>)}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p className="text-xs text-muted px-4 py-3 border-t border-line">"Own and shared" means items the person created or that were shared with them.</p>
      </Card>
    </div>
  );
}

export function OrganizationsPage() {
  const { me, can } = useAccess();
  const pager = usePageState([]);
  const [rows, setRows] = useState<Org[] | null>(null);
  const [total, setTotal] = useState(0);
  const [error, setError] = useState<unknown>(null);
  const [creating, setCreating] = useState(false);
  const [suspending, setSuspending] = useState<Org | null>(null);
  const [reactivating, setReactivating] = useState<Org | null>(null);
  const [renaming, setRenaming] = useState<Org | null>(null);
  const load = useCallback(() => {
    access.orgs(pager.size, pager.offset).then((r) => { setRows(r.orgs); setTotal(r.total); }).catch((e) => { setError(e); setRows([]); });
  }, [pager.size, pager.offset]);
  useEffect(() => { if (me?.signed_in) load(); }, [load, me?.signed_in]);
  if (!me?.signed_in) return <NotSignedIn />;
  return (
    <Page title="Organizations" subtitle="Each has its own members, prompts, data and costs"
          actions={can("org.create") ? <button onClick={() => setCreating(true)} className={btn.primary}><Plus size={14} /> Create organization</button> : undefined}>
      <Card>
        <ErrorNotice error={error} className="m-3" compact />
        {rows === null ? <div className="p-6 grid place-items-center text-muted"><Loader2 size={16} className="animate-spin" /></div>
          : rows.length === 0 ? <Empty>No organizations.</Empty> : (
          <table className="w-full text-sm">
            <thead className="text-xs text-muted border-b border-line"><tr><th className={th}>Organization</th><th className={th}>ID</th><th className={th}>Status</th><th className={th}>Self-approval</th><th className={th}><span className="sr-only">Actions</span></th></tr></thead>
            <tbody>
              {rows.map((o) => (
                <tr key={o.org_id} className="border-b border-line last:border-0">
                  <td className={td}><span className="inline-flex items-center gap-2"><Building2 size={14} className="text-muted" />{o.name}</span>
                    {o.org_id === me.active_org?.org_id && <span className="ml-2"><Badge tone="accent">active</Badge></span>}</td>
                  <td className={`${td} font-mono text-xs`}>{o.org_id}</td>
                  <td className={td}><Badge tone={o.status === "active" ? "ok" : "warn"}>{o.status}</Badge></td>
                  <td className={td}><Badge tone={o.self_approval === "blocked" ? "muted" : "accent"}>{o.self_approval === "blocked" ? "another person approves" : "allowed"}</Badge></td>
                  <td className={`${td} text-right`}><span className="inline-flex items-center gap-1">
                    {can("org.rename") && <IconButton icon={Pencil} label={`Rename ${o.name}`} tip="Rename this organization" blocked={o.org_id === DEFAULT_ORG_ID ? DEFAULT_ORG_LOCKED : null} disabled={o.org_id === DEFAULT_ORG_ID} onClick={() => setRenaming(o)} />}
                    {can("org.manage") && (o.status === "active"
                      ? <IconButton icon={Ban} danger label={`Suspend ${o.name}`} tip="Suspend this organization" blocked={o.org_id === DEFAULT_ORG_ID ? DEFAULT_ORG_LOCKED : null} disabled={o.org_id === DEFAULT_ORG_ID} onClick={() => setSuspending(o)} />
                      : <IconButton icon={RotateCcw} label={`Reactivate ${o.name}`} tip="Reactivate this organization" onClick={() => setReactivating(o)} />)}
                  </span></td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        <Pagination total={total} page={pager.page} size={pager.size} onPage={pager.setPage} onSize={pager.setSize} />
      </Card>
      {suspending && (
        <ConfirmDialog title={`Suspend ${suspending.name}?`} subtitle="Organization" action="Suspend organization" icon={Ban} check={() => access.orgImpact(suspending.org_id)} onClose={() => setSuspending(null)}
                       onConfirm={() => access.setOrgStatus(suspending.org_id, "suspended").then(() => { setSuspending(null); load(); })}>
          <p>Nobody but a platform administrator can work in <b>{suspending.name}</b> while it is suspended. Nothing is deleted, and you can reactivate it at any time.</p>
        </ConfirmDialog>)}
      {reactivating && (
        <ConfirmDialog title={`Reactivate ${reactivating.name}?`} subtitle="Organization" action="Reactivate organization" icon={RotateCcw} onClose={() => setReactivating(null)}
                       onConfirm={() => access.setOrgStatus(reactivating.org_id, "active").then(() => { setReactivating(null); load(); })}>
          <p>The people of <b>{reactivating.name}</b> can sign in and work again, with the roles they had. Nothing was deleted.</p>
        </ConfirmDialog>)}
      {renaming && <RenameOrg org={renaming} onClose={() => setRenaming(null)} onDone={() => { setRenaming(null); load(); }} />}
      {creating && <CreateOrg onClose={() => setCreating(false)} onDone={() => { setCreating(false); load(); }} />}
    </Page>
  );
}

const NAME_RULE = "2 to 60 characters: letters, digits, spaces and & - ' . ( ) , only. Capital letters and extra spaces do not make a name different.";

function RenameOrg({ org, onClose, onDone }: { org: Org; onClose: () => void; onDone: () => void }) {
  const [name, setName] = useState(org.name);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const save = async () => {
    setBusy(true); setError(null);
    try { await access.renameOrg(org.org_id, name.trim()); onDone(); } catch (e) { setError(e); setBusy(false); }
  };
  const same = name.trim() === org.name;
  return (
    <Modal title="Rename organization" subtitle={`The ID ${org.org_id} stays the same.`} onClose={onClose}
           footer={<><button onClick={onClose} className={btn.secondary}>Cancel</button>
                     <button onClick={save} disabled={busy || same || name.trim().length < 2} className={btn.primary}>{busy && <Loader2 size={14} className="animate-spin" />} Save name</button></>}>
      <div className="space-y-3 text-sm">
        <label className="block">Name<input value={name} onChange={(e) => setName(e.target.value)} maxLength={100} aria-describedby="org-name-rule" className="mt-1 w-full rounded-lg border border-line bg-bg px-3 py-1.5" /></label>
        <p id="org-name-rule" className="text-xs text-muted">{NAME_RULE}</p>
        <ErrorNotice error={error} compact />
      </div>
    </Modal>
  );
}

function CreateOrg({ onClose, onDone }: { onClose: () => void; onDone: () => void }) {
  const [name, setName] = useState("");
  const [id, setId] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const slug = id || name.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "").slice(0, 63);
  const save = async () => {
    setBusy(true); setError(null);
    try { await access.createOrg(slug, name.trim()); onDone(); } catch (e) { setError(e); setBusy(false); }
  };
  return (
    <Modal title="Create organization" subtitle="Next, add its first administrator on Access & roles." onClose={onClose}
           footer={<><button onClick={onClose} className={btn.secondary}>Cancel</button>
                     <button onClick={save} disabled={busy || !name.trim() || slug.length < 2} className={btn.primary}>{busy ? <Loader2 size={14} className="animate-spin" /> : <Plus size={14} />} Create organization</button></>}>
      <div className="space-y-3 text-sm">
        <label className="block">Name<input value={name} onChange={(e) => setName(e.target.value)} className="mt-1 w-full rounded-lg border border-line bg-bg px-3 py-1.5" placeholder="Benefits Team" /></label>
        <label className="block">ID<input value={slug} onChange={(e) => setId(e.target.value)} className="mt-1 w-full rounded-lg border border-line bg-bg px-3 py-1.5 font-mono" /></label>
        <ErrorNotice error={error} compact />
      </div>
    </Modal>
  );
}
