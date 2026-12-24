import { Loader2, Trash2, UserCheck, UserPlus } from "lucide-react";
import { useId, useState } from "react";
import { access, Impact, Org, Person, RoleInfo } from "../../api";
import { ConfirmDialog } from "../Confirm";
import { btn, ErrorNotice, Modal } from "../ui";
import { ROLE_NAME, nameOf } from "./shared";

export const EMAIL = /^[^@\s]+@[^@\s]+\.[^@\s]{2,}$/;

/** Add a person (e-mail, name, roles in one step) or edit one (name, roles; the e-mail only while invited). Never an
 *  organization: a person belongs to the organization they were added to (UM-D1). */
export function PersonDialog({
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
