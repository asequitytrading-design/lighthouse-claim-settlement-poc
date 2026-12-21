// Move a person to another organization (item UM4, UM-D12): superadmins only, from the person's row on People. First the
// organization, the roles there and, when they own prompts, datasets or use cases, who owns those next; then a confirmation that reads what the
// move changes from the server (GET .../move/impact) and asks for a reason, which is kept in the audit.
import { ArrowRightLeft, Loader2 } from "lucide-react";
import { useEffect, useId, useState } from "react";
import { access, MoveImpact, Org, Person, RoleInfo } from "../api";
import { ConfirmDialog } from "./Confirm";
import { btn, ErrorNotice, Modal } from "./ui";

const field = "mt-1 w-full rounded-lg border border-line bg-bg px-3 py-1.5";

export function PersonMove({
  person,
  name,
  roles,
  roleName,
  onClose,
  onDone,
}: {
  person: Person;
  name: string;
  roles: RoleInfo[];
  roleName: (role: string) => string;
  onClose: () => void;
  onDone: (text: string) => void;
}) {
  const ids = { org: useId(), owner: useId(), roles: useId(), ownerHint: useId() };
  const [base, setBase] = useState<MoveImpact | null>(null);
  const [orgs, setOrgs] = useState<Org[] | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [to, setTo] = useState("");
  const [chosen, setChosen] = useState<string[]>([]);
  const [owner, setOwner] = useState("");
  const [confirming, setConfirming] = useState(false);
  useEffect(() => {
    access.moveImpact(person.principal_id).then(setBase).catch(setError);
    access
      .orgs(100, 0)
      .then((r) => setOrgs(r.orgs))
      .catch(setError);
  }, [person.principal_id]);
  const from = base?.from_org;
  const targets = (orgs ?? []).filter((o) => o.status === "active" && o.org_id !== from?.org_id);
  const target = targets.find((o) => o.org_id === to);
  const needsOwner = (base?.owns ?? 0) > 0;
  const ready = !!base && !base.blockers.length && !!target && chosen.length > 0 && (!needsOwner || !!owner);
  const toggle = (role: string) => setChosen((c) => (c.includes(role) ? c.filter((r) => r !== role) : [...c, role]));

  if (confirming && target && from)
    return (
      <ConfirmDialog
        title={`Move ${name} to ${target.name}?`}
        subtitle={`From ${from.name}`}
        action="Move person"
        icon={ArrowRightLeft}
        check={() => access.moveImpact(person.principal_id, target.org_id)}
        reason={{ label: "Reason (kept in the audit)", min: 5, max: 500 }}
        onClose={() => setConfirming(false)}
        onConfirm={(why) =>
          access
            .movePerson(person.principal_id, {
              from_org_id: from.org_id,
              to_org_id: target.org_id,
              roles: chosen,
              ...(needsOwner ? { new_owner_id: owner } : {}),
              reason: why,
            })
            .then(() => onDone(`${name} moved to ${target.name}`))
        }
      >
        <p>
          <b>{name}</b> joins {target.name} as {chosen.map(roleName).join(" and ")}. They sign in again to open it.
        </p>
      </ConfirmDialog>
    );

  return (
    <Modal
      title={`Move ${name} to another organization`}
      subtitle={from ? `From ${from.name}. Only superadmins move people.` : "Only superadmins move people."}
      onClose={onClose}
      footer={
        <>
          <button onClick={onClose} className={btn.secondary}>
            Cancel
          </button>
          <button onClick={() => setConfirming(true)} disabled={!ready} className={btn.primary}>
            <ArrowRightLeft size={14} /> Review move
          </button>
        </>
      }
    >
      <div className="space-y-3 text-sm">
        <ErrorNotice error={error} compact />
        {!base || orgs === null ? (
          !error && (
            <div className="grid place-items-center py-6 text-muted">
              <Loader2 size={16} className="animate-spin" aria-label="Loading" />
            </div>
          )
        ) : base.blockers.length ? (
          <div role="alert" className="rounded-lg border border-bad/40 bg-bad/10 px-3 py-2 space-y-1">
            <p className="font-medium">This person cannot be moved now.</p>
            <ul className="list-disc pl-5">
              {base.blockers.map((b, i) => (
                <li key={i}>
                  {b} {base.next[i] && <span className="text-muted">Next: {base.next[i]}.</span>}
                </li>
              ))}
            </ul>
          </div>
        ) : (
          <>
            <div>
              <label htmlFor={ids.org} className="block">
                Organization
              </label>
              <select id={ids.org} value={to} onChange={(e) => setTo(e.target.value)} className={field}>
                <option value="">Choose an organization</option>
                {targets.map((o) => (
                  <option key={o.org_id} value={o.org_id}>
                    {o.name}
                  </option>
                ))}
              </select>
            </div>
            <fieldset aria-describedby={ids.roles}>
              <legend>Roles there</legend>
              <p id={ids.roles} className="text-xs text-muted">
                At least one. Their roles in {from?.name} end; platform roles do not change.
              </p>
              <div className="mt-1 space-y-1">
                {roles.map((r) => (
                  <label key={r.name} className="flex items-start gap-2 rounded-lg px-2 py-1 hover:bg-sunken">
                    <input type="checkbox" className="mt-1" checked={chosen.includes(r.name)} onChange={() => toggle(r.name)} />
                    <span>
                      <span className="font-medium">{roleName(r.name)}</span>
                      <span className="block text-xs text-muted">{r.description}</span>
                    </span>
                  </label>
                ))}
              </div>
            </fieldset>
            {needsOwner && (
              <div>
                <label htmlFor={ids.owner} className="block">
                  New owner of what they own
                </label>
                <select
                  id={ids.owner}
                  value={owner}
                  onChange={(e) => setOwner(e.target.value)}
                  aria-describedby={ids.ownerHint}
                  className={field}
                >
                  <option value="">Choose a member of {from?.name}</option>
                  {base.owners.map((o) => (
                    <option key={o.principal_id} value={o.principal_id}>
                      {o.display_name}
                    </option>
                  ))}
                </select>
                <p id={ids.ownerHint} className="text-xs text-muted mt-1">
                  {base.owners.length
                    ? `They own ${base.owns} prompt${base.owns === 1 ? "" : "s"}, dataset${base.owns === 1 ? "" : "s"} or use case${base.owns === 1 ? "" : "s"} in ${from?.name}; they stay there.`
                    : `Nobody else in ${from?.name} changes prompts. Give someone there the developer role first.`}
                </p>
              </div>
            )}
          </>
        )}
      </div>
    </Modal>
  );
}
