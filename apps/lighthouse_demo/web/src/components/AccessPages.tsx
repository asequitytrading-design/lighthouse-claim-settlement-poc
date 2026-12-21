// Access & roles and Organizations (ADR-028, items AC6, UM2 and UM4). People, group mappings and the audit of the
// active organization, its settings (self-approval, AC13) and the platform roles; organizations for platform administrators.
// Lists page on the server; every change goes through the API's rules (who manages whom, UM-D6; nobody changes their own
// roles; every org keeps an admin).
import {
  AlertTriangle,
  ArrowRightLeft,
  Ban,
  Building2,
  FileUp,
  Loader2,
  Mail,
  Pencil,
  Plus,
  RotateCcw,
  Search,
  ShieldCheck,
  Trash2,
  UserCheck,
  UserPlus,
  Users,
} from "lucide-react";
import { useCallback, useEffect, useId, useState } from "react";
import { access, AuditEvent, Impact, Mapping, Org, PeoplePage, Person, RoleInfo } from "../api";
import { announce } from "./a11y";
import { useAccess } from "./Access";
import { ConfirmDialog } from "./Confirm";
import Page, { Card } from "./Page";
import { PeopleImport } from "./PeopleImport";
import { PersonMove } from "./PersonMove";
import { Badge, btn, Empty, ErrorNotice, IconButton, Modal, Pagination, Stat, StatusFilter, Tabs, usePageState } from "./ui";

const th = "text-left font-medium px-3 py-2";
const td = "px-3 py-2 align-top";

const DEFAULT_ORG_ID = "agenticplatform";
const DEFAULT_ORG_LOCKED = "Platform Team comes with the platform, so it cannot be renamed or suspended.";

function NotSignedIn() {
  return (
    <Page title="Access & roles" subtitle="Who can do what in each organization">
      <Card className="p-6 text-sm text-muted">
        Access control is not active for this session.{" "}
        <a className={btn.link} href="/signin">
          Sign in
        </a>{" "}
        to see your organization's members and roles.
      </Card>
    </Page>
  );
}

export function AccessPage() {
  const { me, can, refresh } = useAccess();
  const [renaming, setRenaming] = useState(false);
  const [tab, setTab] = useState<"people" | "platform" | "groups" | "settings" | "audit">("people");
  const [roles, setRoles] = useState<RoleInfo[]>([]);
  useEffect(() => {
    if (me?.signed_in)
      access
        .roles()
        .then(setRoles)
        .catch(() => setRoles([]));
  }, [me?.signed_in]);
  if (!me?.signed_in || !me.active_org) return <NotSignedIn />;
  const org = me.active_org;
  const orgRoles = roles.filter((r) => r.scope === "org");
  return (
    <Page
      title="Access & roles"
      subtitle={org.name}
      actions={
        can("org.rename") ? (
          <IconButton
            icon={Pencil}
            label={`Rename ${org.name}`}
            tip="Rename this organization"
            blocked={org.org_id === DEFAULT_ORG_ID ? DEFAULT_ORG_LOCKED : null}
            disabled={org.org_id === DEFAULT_ORG_ID}
            onClick={() => setRenaming(true)}
          />
        ) : undefined
      }
    >
      {renaming && (
        <RenameOrg
          org={org}
          onClose={() => setRenaming(false)}
          onDone={() => {
            setRenaming(false);
            refresh();
          }}
        />
      )}
      <Tabs
        tabs={[
          { id: "people", label: "People" },
          ...(can("access.grant.any") ? [{ id: "platform" as const, label: "Platform roles" }] : []),
          { id: "groups", label: "Identity-provider groups" },
          { id: "settings" as const, label: "Settings" },
          ...(can("access.audit.view") ? [{ id: "audit" as const, label: "Audit" }] : []),
        ]}
        value={tab}
        onChange={setTab}
      />
      {tab === "people" && <People org={org} roles={orgRoles} me={me.principal?.principal_id} />}
      {tab === "platform" && <PlatformRoles me={me.principal?.principal_id} />}
      {tab === "groups" && <Groups org={org} roles={orgRoles} manage={can("org.member.manage")} />}
      {tab === "settings" && <Settings org={org} manage={can("org.settings.manage")} />}
      {tab === "audit" && <Audit org={org} />}
      <RoleGuide roles={roles} />
    </Page>
  );
}

const ROLE_NAME = (role: string) => ROLE_LABEL[role] ?? role.replace("_", " ");
const SUPERADMINS_ONLY = "Only a superadmin manages this person.";
const STATUS_TONE: Record<string, string> = { active: "ok", invited: "accent", suspended: "warn" };
const nameOf = (p: Person) => p.display_name || p.email || p.principal_id;
const when = (value: string | null) => (value ? value.replace("T", " ").slice(0, 16) : "never");

function RoleBadges({ person }: { person: Person }) {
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

function People({ org, roles, me }: { org: Org; roles: RoleInfo[]; me?: string }) {
  const { can } = useAccess();
  const [q, setQ] = useState("");
  const [query, setQuery] = useState("");
  const [status, setStatus] = useState("all");
  const pager = usePageState([org.org_id, query, status]);
  const [data, setData] = useState<PeoplePage | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [editing, setEditing] = useState<Person | "new" | null>(null);
  const [importing, setImporting] = useState(false);
  const [firstAdmin, setFirstAdmin] = useState(false);
  const [suspending, setSuspending] = useState<Person | null>(null);
  const [reactivating, setReactivating] = useState<Person | null>(null);
  const [removing, setRemoving] = useState<Person | null>(null);
  const [moving, setMoving] = useState<Person | null>(null);
  const moves = can("access.grant.any"); // UM4: superadmins move people (the API checks it again)
  const load = useCallback(() => {
    setError(null);
    access
      .people(org.org_id, pager.size, pager.offset, query, status === "all" ? "" : status)
      .then(setData)
      .catch((e) => {
        setError(e);
        setData({ people: [], total: 0, counts: { people: 0, invited: 0, suspended: 0 }, has_org_admin: true, manage: null });
      });
  }, [org.org_id, pager.size, pager.offset, query, status]);
  useEffect(load, [load]);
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

const EMAIL = /^[^@\s]+@[^@\s]+\.[^@\s]{2,}$/;

/** Add a person (e-mail, name, roles in one step) or edit one (name, roles; the e-mail only while invited). Never an
 *  organization: a person belongs to the organization they were added to (UM-D1). */
function PersonDialog({
  org,
  roles,
  person,
  preset,
  onClose,
  onDone,
}: {
  org: Org;
  roles: RoleInfo[];
  person: Person | null;
  preset?: string[];
  onClose: () => void;
  onDone: (text: string) => void;
}) {
  const ids = { email: useId(), name: useId(), roles: useId(), hint: useId() };
  const fromGroup = new Set((person?.roles ?? []).filter((r) => r.source === "idp_group").map((r) => r.role));
  const manual = (person?.roles ?? []).filter((r) => r.source !== "idp_group");
  const [email, setEmail] = useState(person?.email ?? "");
  const [name, setName] = useState(person?.display_name ?? "");
  const [chosen, setChosen] = useState<string[]>(preset ?? manual.map((r) => r.role));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [confirming, setConfirming] = useState(false);
  const emailEditable = !person || person.status === "invited";
  const emailBad = emailEditable && email.trim().length > 0 && !EMAIL.test(email.trim());
  const removed = manual.filter((r) => !chosen.includes(r.role));
  const toggle = (role: string) => setChosen((c) => (c.includes(role) ? c.filter((r) => r !== role) : [...c, role]));
  const save = async () => {
    setBusy(true);
    setError(null);
    try {
      if (person) {
        const changed = emailEditable && email.trim() !== (person.email ?? "") ? email.trim() : undefined;
        await access.editPerson(org.org_id, person.principal_id, name.trim(), chosen, changed);
        onDone(`${name.trim()} saved`);
      } else {
        const done = await access.addPerson(org.org_id, email.trim(), name.trim(), chosen);
        onDone(done.outcome === "invited" ? `${name.trim()} added; they can sign in now` : `${name.trim()} has the roles now`);
      }
    } catch (e) {
      setError(e);
      setBusy(false);
      setConfirming(false);
    }
  };
  const ready = !busy && name.trim().length > 0 && chosen.length > 0 && (!emailEditable || EMAIL.test(email.trim()));
  const removedImpact = (): Promise<Impact> =>
    Promise.all(removed.map((r) => access.bindingImpact(r.binding_id))).then((all) => ({
      blockers: all.flatMap((i) => i.blockers),
      next: all.flatMap((i) => i.next),
      effects: all.flatMap((i) => i.effects),
    }));
  if (confirming)
    return (
      <ConfirmDialog
        title={`Remove ${removed.length === 1 ? "a role" : "roles"} of ${name.trim() || "this person"}?`}
        subtitle={org.name}
        action="Save and remove roles"
        icon={Trash2}
        check={removedImpact}
        onClose={() => setConfirming(false)}
        onConfirm={save}
      >
        <p>
          They lose {removed.map((r) => ROLE_NAME(r.role)).join(" and ")} in {org.name} at once
          {chosen.length ? ` and keep ${chosen.map(ROLE_NAME).join(" and ")}` : ""}.
        </p>
      </ConfirmDialog>
    );
  return (
    <Modal
      title={person ? `Edit ${nameOf(person)}` : preset ? "Add org admin" : "Add person"}
      subtitle={
        person
          ? `${org.name}. Their organization does not change here.`
          : `They join ${org.name} and can sign in with single sign-on right away.`
      }
      onClose={onClose}
      footer={
        <>
          <button onClick={onClose} className={btn.secondary}>
            Cancel
          </button>
          <button onClick={() => (removed.length ? setConfirming(true) : save())} disabled={!ready} className={btn.primary}>
            {busy ? <Loader2 size={14} className="animate-spin" /> : person ? <UserCheck size={14} /> : <UserPlus size={14} />}{" "}
            {person ? "Save person" : "Add person"}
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
            disabled={!emailEditable}
            maxLength={254}
            autoComplete="off"
            aria-invalid={emailBad || undefined}
            aria-describedby={ids.hint}
            placeholder="name@example.com"
            className="mt-1 w-full rounded-lg border border-line bg-bg px-3 py-1.5 disabled:opacity-60"
          />
          <p id={ids.hint} className={`text-xs mt-1 ${emailBad ? "text-bad" : "text-muted"}`}>
            {emailBad
              ? "An e-mail address looks like name@example.com."
              : emailEditable
                ? "The address they sign in with. It links to their account at their first sign-in."
                : "It comes from their sign-in service now that they have signed in."}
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
        <fieldset aria-describedby={ids.roles}>
          <legend>Roles</legend>
          <p id={ids.roles} className="text-xs text-muted">
            At least one. Most people need one; a developer who also reviews ticks both.
          </p>
          <div className="mt-1 space-y-1">
            {roles.map((r) => (
              <label key={r.name} className="flex items-start gap-2 rounded-lg px-2 py-1 hover:bg-sunken">
                <input
                  type="checkbox"
                  className="mt-1"
                  checked={chosen.includes(r.name) || fromGroup.has(r.name)}
                  disabled={fromGroup.has(r.name)}
                  onChange={() => toggle(r.name)}
                />
                <span>
                  <span className="font-medium">{ROLE_NAME(r.name)}</span>
                  {fromGroup.has(r.name) && <span className="text-xs text-muted"> (from a group: it follows the group)</span>}
                  <span className="block text-xs text-muted">{r.description}</span>
                </span>
              </label>
            ))}
          </div>
        </fieldset>
        <ErrorNotice error={error} compact />
      </div>
    </Modal>
  );
}

const PLATFORM_ROLES = ["superadmin", "auditor"];

/** Superadmins and auditors (UM2): only superadmins see this tab, add people to it and remove a platform role. */
function PlatformRoles({ me }: { me?: string }) {
  const pager = usePageState([]);
  const [rows, setRows] = useState<Person[] | null>(null);
  const [total, setTotal] = useState(0);
  const [error, setError] = useState<unknown>(null);
  const [adding, setAdding] = useState(false);
  const [revoking, setRevoking] = useState<{ person: Person; binding_id: string; role: string } | null>(null);
  const load = useCallback(() => {
    access
      .platformPeople(pager.size, pager.offset)
      .then((r) => {
        setRows(r.people);
        setTotal(r.total);
      })
      .catch((e) => {
        setError(e);
        setRows([]);
      });
  }, [pager.size, pager.offset]);
  useEffect(load, [load]);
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

function Groups({ org, roles, manage }: { org: Org; roles: RoleInfo[]; manage: boolean }) {
  const [rows, setRows] = useState<Mapping[] | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [group, setGroup] = useState("");
  const [role, setRole] = useState("viewer");
  const load = useCallback(() => {
    access
      .mappings(org.org_id)
      .then(setRows)
      .catch((e) => {
        setError(e);
        setRows([]);
      });
  }, [org.org_id]);
  useEffect(load, [load]);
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

function Audit({ org }: { org: Org }) {
  const pager = usePageState([org.org_id]);
  const [rows, setRows] = useState<AuditEvent[] | null>(null);
  const [total, setTotal] = useState(0);
  const [error, setError] = useState<unknown>(null);
  useEffect(() => {
    access
      .audit(pager.size, pager.offset, org.org_id)
      .then((r) => {
        setRows(r.events);
        setTotal(r.total);
      })
      .catch((e) => {
        setError(e);
        setRows([]);
      });
  }, [org.org_id, pager.size, pager.offset]);
  const tone = (o: string) => (o === "allow" ? "ok" : o === "would_deny" ? "warn" : "bad");
  return (
    <Card>
      <div className="px-3 py-2 border-b border-line text-sm text-muted">
        Sign-ins, role changes and refused actions in {org.name}, newest first. No prompt or response text is kept here.
      </div>
      <ErrorNotice error={error} className="m-3" compact />
      {rows === null ? (
        <div className="p-6 grid place-items-center text-muted">
          <Loader2 size={16} className="animate-spin" />
        </div>
      ) : rows.length === 0 ? (
        <Empty>No access events yet.</Empty>
      ) : (
        <table className="w-full text-sm">
          <thead className="text-xs text-muted border-b border-line">
            <tr>
              <th className={th}>When</th>
              <th className={th}>Action</th>
              <th className={th}>Outcome</th>
              <th className={th}>Reason</th>
              <th className={th}>Target</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((e) => (
              <tr key={e.event_id} className="border-b border-line last:border-0">
                <td className={`${td} text-xs text-muted whitespace-nowrap`}>{e.occurred_at?.replace("T", " ").slice(0, 19)}</td>
                <td className={`${td} font-mono text-xs`}>{e.action}</td>
                <td className={td}>
                  <Badge tone={tone(e.outcome)}>{e.outcome.replace("_", " ")}</Badge>
                </td>
                <td className={`${td} text-xs`}>{e.reason ?? ""}</td>
                <td className={`${td} text-xs text-muted`}>
                  {e.target_type ? `${e.target_type}${e.target_id ? ` ${e.target_id}` : ""}` : ""}
                </td>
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
  {
    value: "allowed" as const,
    label: "Allowed",
    text: "The author of a version may approve and publish it. The decision is recorded as self-approved and marked on Review & Publish. Suits experiments and small teams.",
  },
  {
    value: "blocked" as const,
    label: "Another person approves",
    text: "A developer, reviewer or org admin other than the author approves and publishes. Use it for work heading to production.",
  },
];

function Settings({ org, manage }: { org: Org; manage: boolean }) {
  const { refresh } = useAccess();
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const current = org.self_approval ?? "allowed";
  const choose = async (value: "allowed" | "blocked") => {
    if (value === current) return;
    setSaving(true);
    setError(null);
    try {
      await access.setSelfApproval(org.org_id, value);
      await refresh();
    } catch (e) {
      setError(e);
    } finally {
      setSaving(false);
    }
  };
  return (
    <Card className="p-4 space-y-3">
      <div>
        <div className="text-sm font-medium">Self-approval of prompt versions</div>
        <div className="text-xs text-muted">
          May authors approve their own prompt versions?{!manage && " Only an org admin changes this."}
        </div>
      </div>
      <ErrorNotice error={error} compact />
      <div className="grid md:grid-cols-2 gap-2">
        {SELF_APPROVAL.map((o) => (
          <label
            key={o.value}
            className={`rounded-lg border p-3 text-sm flex gap-2 ${current === o.value ? "border-accent bg-accent/5" : "border-line"} ${manage && !saving ? "cursor-pointer hover:bg-sunken" : "opacity-80"}`}
          >
            <input
              type="radio"
              name="self-approval"
              className="mt-1"
              checked={current === o.value}
              disabled={!manage || saving}
              onChange={() => choose(o.value)}
            />
            <span>
              <span className="font-medium">{o.label}</span>
              {current === o.value && (
                <span className="ml-2">
                  <Badge tone="accent">current</Badge>
                </span>
              )}
              <span className="block text-xs text-muted mt-0.5">{o.text}</span>
            </span>
          </label>
        ))}
      </div>
      {saving && (
        <div className="text-xs text-muted">
          <Loader2 size={12} className="inline animate-spin mr-1" />
          Saving…
        </div>
      )}
    </Card>
  );
}

// Roles as tables (X-13): who each role is for, then what each role can do. Built from the role
// catalogue the API returns (config/access/roles.yaml), so the tables always match what is enforced.
const ROLE_LABEL: Record<string, string> = {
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

function RoleGuide({ roles }: { roles: RoleInfo[] }) {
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
    access
      .orgs(pager.size, pager.offset)
      .then((r) => {
        setRows(r.orgs);
        setTotal(r.total);
      })
      .catch((e) => {
        setError(e);
        setRows([]);
      });
  }, [pager.size, pager.offset]);
  useEffect(() => {
    if (me?.signed_in) load();
  }, [load, me?.signed_in]);
  if (!me?.signed_in) return <NotSignedIn />;
  return (
    <Page
      title="Organizations"
      subtitle="Each has its own members, prompts, data and costs"
      actions={
        can("org.create") ? (
          <button onClick={() => setCreating(true)} className={btn.primary}>
            <Plus size={14} /> Create organization
          </button>
        ) : undefined
      }
    >
      <Card>
        <ErrorNotice error={error} className="m-3" compact />
        {rows === null ? (
          <div className="p-6 grid place-items-center text-muted">
            <Loader2 size={16} className="animate-spin" />
          </div>
        ) : rows.length === 0 ? (
          <Empty>No organizations.</Empty>
        ) : (
          <table className="w-full text-sm">
            <thead className="text-xs text-muted border-b border-line">
              <tr>
                <th className={th}>Organization</th>
                <th className={th}>ID</th>
                <th className={th}>Status</th>
                <th className={th}>Self-approval</th>
                <th className={th}>Actions</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((o) => (
                <tr key={o.org_id} className="border-b border-line last:border-0">
                  <td className={td}>
                    <span className="inline-flex items-center gap-2">
                      <Building2 size={14} className="text-muted" />
                      {o.name}
                    </span>
                    {o.org_id === me.active_org?.org_id && (
                      <span className="ml-2">
                        <Badge tone="accent">active</Badge>
                      </span>
                    )}
                  </td>
                  <td className={`${td} font-mono text-xs`}>{o.org_id}</td>
                  <td className={td}>
                    <Badge tone={o.status === "active" ? "ok" : "warn"}>{o.status}</Badge>
                  </td>
                  <td className={td}>
                    <Badge tone={o.self_approval === "blocked" ? "muted" : "accent"}>
                      {o.self_approval === "blocked" ? "another person approves" : "allowed"}
                    </Badge>
                  </td>
                  <td className={`${td} text-right`}>
                    <span className="inline-flex items-center gap-1">
                      {can("org.rename") && (
                        <IconButton
                          icon={Pencil}
                          label={`Rename ${o.name}`}
                          tip="Rename this organization"
                          blocked={o.org_id === DEFAULT_ORG_ID ? DEFAULT_ORG_LOCKED : null}
                          disabled={o.org_id === DEFAULT_ORG_ID}
                          onClick={() => setRenaming(o)}
                        />
                      )}
                      {can("org.manage") &&
                        (o.status === "active" ? (
                          <IconButton
                            icon={Ban}
                            danger
                            label={`Suspend ${o.name}`}
                            tip="Suspend this organization"
                            blocked={o.org_id === DEFAULT_ORG_ID ? DEFAULT_ORG_LOCKED : null}
                            disabled={o.org_id === DEFAULT_ORG_ID}
                            onClick={() => setSuspending(o)}
                          />
                        ) : (
                          <IconButton
                            icon={RotateCcw}
                            label={`Reactivate ${o.name}`}
                            tip="Reactivate this organization"
                            onClick={() => setReactivating(o)}
                          />
                        ))}
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        <Pagination total={total} page={pager.page} size={pager.size} onPage={pager.setPage} onSize={pager.setSize} />
      </Card>
      {suspending && (
        <ConfirmDialog
          title={`Suspend ${suspending.name}?`}
          subtitle="Organization"
          action="Suspend organization"
          icon={Ban}
          check={() => access.orgImpact(suspending.org_id)}
          onClose={() => setSuspending(null)}
          onConfirm={() =>
            access.setOrgStatus(suspending.org_id, "suspended").then(() => {
              setSuspending(null);
              load();
            })
          }
        >
          <p>
            Nobody but a platform administrator can work in <b>{suspending.name}</b> while it is suspended. Nothing is deleted, and you can
            reactivate it at any time.
          </p>
        </ConfirmDialog>
      )}
      {reactivating && (
        <ConfirmDialog
          title={`Reactivate ${reactivating.name}?`}
          subtitle="Organization"
          action="Reactivate organization"
          icon={RotateCcw}
          onClose={() => setReactivating(null)}
          onConfirm={() =>
            access.setOrgStatus(reactivating.org_id, "active").then(() => {
              setReactivating(null);
              load();
            })
          }
        >
          <p>
            The people of <b>{reactivating.name}</b> can sign in and work again, with the roles they had. Nothing was deleted.
          </p>
        </ConfirmDialog>
      )}
      {renaming && (
        <RenameOrg
          org={renaming}
          onClose={() => setRenaming(null)}
          onDone={() => {
            setRenaming(null);
            load();
          }}
        />
      )}
      {creating && (
        <CreateOrg
          onClose={() => setCreating(false)}
          onDone={() => {
            setCreating(false);
            load();
          }}
        />
      )}
    </Page>
  );
}

const NAME_RULE =
  "2 to 60 characters: letters, digits, spaces and & - ' . ( ) , only. Capital letters and extra spaces do not make a name different.";

function RenameOrg({ org, onClose, onDone }: { org: Org; onClose: () => void; onDone: () => void }) {
  const [name, setName] = useState(org.name);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const save = async () => {
    setBusy(true);
    setError(null);
    try {
      await access.renameOrg(org.org_id, name.trim());
      onDone();
    } catch (e) {
      setError(e);
      setBusy(false);
    }
  };
  const same = name.trim() === org.name;
  return (
    <Modal
      title="Rename organization"
      subtitle={`The ID ${org.org_id} stays the same.`}
      onClose={onClose}
      footer={
        <>
          <button onClick={onClose} className={btn.secondary}>
            Cancel
          </button>
          <button onClick={save} disabled={busy || same || name.trim().length < 2} className={btn.primary}>
            {busy && <Loader2 size={14} className="animate-spin" />} Save name
          </button>
        </>
      }
    >
      <div className="space-y-3 text-sm">
        <label className="block">
          Name
          <input
            value={name}
            onChange={(e) => setName(e.target.value)}
            maxLength={100}
            aria-describedby="org-name-rule"
            className="mt-1 w-full rounded-lg border border-line bg-bg px-3 py-1.5"
          />
        </label>
        <p id="org-name-rule" className="text-xs text-muted">
          {NAME_RULE}
        </p>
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
  const slug =
    id ||
    name
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, "-")
      .replace(/^-|-$/g, "")
      .slice(0, 63);
  const save = async () => {
    setBusy(true);
    setError(null);
    try {
      await access.createOrg(slug, name.trim());
      onDone();
    } catch (e) {
      setError(e);
      setBusy(false);
    }
  };
  return (
    <Modal
      title="Create organization"
      subtitle="Next, add its first administrator on Access & roles."
      onClose={onClose}
      footer={
        <>
          <button onClick={onClose} className={btn.secondary}>
            Cancel
          </button>
          <button onClick={save} disabled={busy || !name.trim() || slug.length < 2} className={btn.primary}>
            {busy ? <Loader2 size={14} className="animate-spin" /> : <Plus size={14} />} Create organization
          </button>
        </>
      }
    >
      <div className="space-y-3 text-sm">
        <label className="block">
          Name
          <input
            value={name}
            onChange={(e) => setName(e.target.value)}
            className="mt-1 w-full rounded-lg border border-line bg-bg px-3 py-1.5"
            placeholder="Benefits Team"
          />
        </label>
        <label className="block">
          ID
          <input
            value={slug}
            onChange={(e) => setId(e.target.value)}
            className="mt-1 w-full rounded-lg border border-line bg-bg px-3 py-1.5 font-mono"
          />
        </label>
        <ErrorNotice error={error} compact />
      </div>
    </Modal>
  );
}
