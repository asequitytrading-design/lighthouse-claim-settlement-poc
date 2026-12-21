// Sharing and cloning prompts (ADR-043): who can view or edit a prompt, and a copy of one's own to work on.
// The rules are enforced by the API (access/sharing.py); this only offers what can work.
import { useEffect, useState } from "react";
import { Copy, Loader2, Share2, UserCog, X } from "lucide-react";
import { api, CloneResult, PromptAccess, PromptShares, ShareWith } from "../api";
import { announce } from "./a11y";
import { ConfirmDialog } from "./Confirm";
import { Badge, btn, Empty, ErrorNotice, IconButton, InfoButton, Modal, usePagination } from "./ui";

const field = "rounded-lg border border-line bg-bg px-3 py-1.5 text-sm";
const short = (name: string) => name.split(".").pop() ?? name;

const LABEL: Record<Exclude<PromptAccess, null>, { text: string; tone: string; title: string }> = {
  owner: { text: "Owner", tone: "accent", title: "You own this prompt: change it, share it, retire it" },
  all: { text: "By role", tone: "muted", title: "Your role sees every prompt of the organization" },
  edit: { text: "Can edit", tone: "ok", title: "Shared with you: add versions and evaluate it" },
  view: { text: "Can view", tone: "muted", title: "Shared with you: read it, try it and clone it" },
  outside: { text: "Can view", tone: "muted", title: "Shared from another organization: read it and clone it" },
};

export function AccessBadge({ access, from }: { access?: PromptAccess; from?: string | null }) {
  const label = access ? LABEL[access] : undefined;
  if (!label) return <span className="text-muted">–</span>;
  return (
    <span className="inline-flex flex-col items-start gap-0.5">
      <Badge tone={label.tone} title={label.title}>
        {label.text}
      </Badge>
      {from && <span className="text-xs text-muted">from {from}</span>}
    </span>
  );
}

/** On a prompt somebody shared with "can view": what that allows, and the way on. */
export function SharedNotice({ from, mayClone, mayTest }: { from?: string | null; mayClone: boolean; mayTest: boolean }) {
  return (
    <div className="mb-4 rounded-lg border border-line bg-sunken px-4 py-3 text-sm">
      <b>Shared with you to view{from ? ` by ${from}` : ""}.</b> You can read and compare its versions
      {mayTest ? " and try them in the Playground" : ""}.
      {mayClone ? " To change it, clone it: the copy is yours." : " To change it, ask its owner for Can edit."}
    </div>
  );
}

export function ShareDialog({ name, onClose }: { name: string; onClose: () => void }) {
  const [data, setData] = useState<PromptShares | null>(null);
  const [who, setWho] = useState("");
  const [access, setAccess] = useState<"view" | "edit">("view");
  const [email, setEmail] = useState("");
  const [owner, setOwner] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(null);
  useEffect(() => {
    api.promptShares(name).then(setData).catch(setError);
  }, [name]);
  const page = usePagination(data?.shares ?? [], [name]);

  async function run(key: string, call: () => Promise<PromptShares>, done: string) {
    setBusy(key);
    setError(null);
    try {
      setData(await call());
      announce(done);
      return true;
    } catch (e) {
      setError(e);
      return false;
    } finally {
      setBusy(null);
    }
  }
  const org = data?.org.name ?? "the organization";
  const shared = new Set((data?.shares ?? []).filter((s) => s.grantee_type === "person").map((s) => s.grantee_id));
  const everyone = (data?.shares ?? []).some((s) => s.grantee_type === "org");
  const free = (data?.people ?? []).filter((p) => !shared.has(p.principal_id));
  const chosen = free.find((p) => p.principal_id === who);
  const viewOnly = !!chosen && !chosen.can_edit; // a role that changes no prompts
  const level = viewOnly ? "view" : access;
  const add = async () => {
    const body: ShareWith = who === "*" ? { access: level, everyone: true } : { access: level, principal_id: who };
    if (await run("add", () => api.sharePrompt(name, body), "Shared")) setWho("");
  };
  const invite = async () => {
    if (await run("email", () => api.sharePrompt(name, { access: "view", email: email.trim() }), "Shared")) setEmail("");
  };
  const give = async () => {
    if (await run("owner", () => api.setPromptOwner(name, owner), "Owner changed")) setOwner("");
  };
  const change = (s: PromptShares["shares"][number], to: "view" | "edit") =>
    run(
      s.share_id,
      () => api.sharePrompt(name, s.grantee_type === "org" ? { access: to, everyone: true } : { access: to, principal_id: s.grantee_id }),
      "Access changed",
    );
  const [stopping, setStopping] = useState<PromptShares["shares"][number] | null>(null);
  const spin = (key: string) => busy === key && <Loader2 size={14} className="animate-spin" />;

  return (
    <Modal
      title={`Share ${short(name)}`}
      subtitle={data ? `${data.owner ? `Owned by ${data.owner.name}` : "No owner yet"} · ${org}` : undefined}
      onClose={onClose}
      footer={
        <button onClick={onClose} className={btn.primary}>
          Done
        </button>
      }
    >
      <ErrorNotice error={error} className="mb-3" compact />
      {!data && !error && (
        <div className="text-sm text-muted">
          <Loader2 size={14} className="inline animate-spin mr-2" />
          Loading…
        </div>
      )}
      {stopping && (
        <ConfirmDialog
          title={`Stop sharing with ${stopping.name}?`}
          subtitle={short(name)}
          action="Stop sharing"
          icon={X}
          onClose={() => setStopping(null)}
          onConfirm={() =>
            api.stopSharing(name, stopping.share_id).then((d) => {
              setData(d);
              setStopping(null);
              announce("Sharing stopped");
            })
          }
        >
          <p>
            {stopping.grantee_type === "org"
              ? "People in the organization no longer see this prompt, unless it is also shared with them by name or their role sees every prompt."
              : "They no longer see this prompt, unless it is also shared with everyone or their role sees every prompt."}
          </p>
          <p className="text-muted">Copies they cloned are theirs and stay.</p>
        </ConfirmDialog>
      )}
      {data && (
        <div className="space-y-5 text-sm">
          <section>
            <h3 className="font-medium mb-2 flex items-center gap-1.5">
              Inside {org}
              <InfoButton label="Can view and Can edit">
                <span className="block">
                  <b>Can view</b>: read it, try it in the Playground and clone it.
                </span>
                <span className="block">
                  <b>Can edit</b>: also add versions and evaluate it, and review it where the role allows. Only the owner and administrators
                  share or retire it.
                </span>
              </InfoButton>
            </h3>
            <div className="flex flex-wrap gap-2">
              <select aria-label="Person" value={who} onChange={(e) => setWho(e.target.value)} className={`${field} flex-1 min-w-0`}>
                <option value="">Choose who</option>
                {!everyone && <option value="*">Everyone in {org}</option>}
                {free.map((p) => (
                  <option key={p.principal_id} value={p.principal_id}>
                    {p.name}
                    {p.email ? ` (${p.email})` : ""}
                  </option>
                ))}
              </select>
              <select
                aria-label="Access"
                value={level}
                onChange={(e) => setAccess(e.target.value as "view" | "edit")}
                disabled={viewOnly}
                className={field}
              >
                <option value="view">Can view</option>
                <option value="edit">Can edit</option>
              </select>
              <button onClick={add} disabled={!who || !!busy} className={btn.primary}>
                {spin("add") || <Share2 size={14} />} Share
              </button>
            </div>
            {viewOnly && <div className="text-xs text-muted mt-1">This person's role does not change prompts, so they can view it.</div>}
          </section>
          <section>
            <h3 className="font-medium mb-2 flex items-center gap-1.5">
              Outside {org}
              <InfoButton label="Sharing outside">
                They see the text and its versions, never evaluations, reviews or records. They can clone it into their own organization.
                They must have signed in once.
              </InfoButton>
            </h3>
            <form
              className="flex flex-wrap gap-2"
              onSubmit={(e) => {
                e.preventDefault();
                invite();
              }}
            >
              <input
                type="email"
                aria-label="E-mail of a person outside"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="name@example.com"
                maxLength={320}
                className={`${field} flex-1 min-w-0`}
              />
              <span className="self-center text-muted px-1">Can view only</span>
              <button type="submit" disabled={!email.includes("@") || !!busy} className={btn.secondary}>
                {spin("email") || <Share2 size={14} />} Share
              </button>
            </form>
          </section>
          <section>
            <h3 className="font-medium mb-2">Shared with</h3>
            {data.shares.length === 0 ? (
              <Empty>Not shared yet.</Empty>
            ) : (
              <div className="rounded-lg border border-line">
                <ul className="divide-y divide-line">
                  {page.visible.map((s) => (
                    <li key={s.share_id} className="flex items-center gap-3 px-3 py-2">
                      <div className="min-w-0 flex-1">
                        <div className="flex items-center gap-2">
                          <span className="truncate">{s.name}</span>
                          {s.outside && <Badge tone="warn">outside</Badge>}
                          {!s.active && (
                            <Badge title="This person is no longer in the organization or their account is disabled">no access now</Badge>
                          )}
                        </div>
                        {s.email && <div className="text-xs text-muted truncate">{s.email}</div>}
                      </div>
                      {s.outside || !s.can_edit || !s.active ? (
                        <span className="text-muted">{s.access === "edit" ? "Can edit" : "Can view"}</span>
                      ) : (
                        <select
                          aria-label={`Access of ${s.name}`}
                          value={s.access}
                          disabled={!!busy}
                          onChange={(e) => change(s, e.target.value as "view" | "edit")}
                          className={field}
                        >
                          <option value="view">Can view</option>
                          <option value="edit">Can edit</option>
                        </select>
                      )}
                      <IconButton
                        icon={X}
                        danger
                        label={`Stop sharing with ${s.name}`}
                        tip="Stop sharing"
                        busy={busy === s.share_id}
                        disabled={!!busy}
                        onClick={() => setStopping(s)}
                      />
                    </li>
                  ))}
                </ul>
                {page.control}
              </div>
            )}
          </section>
          {data.can_assign_owner && (
            <section>
              <h3 className="font-medium mb-2 flex items-center gap-1.5">
                Owner{" "}
                <InfoButton label="Changing the owner">
                  The owner changes, shares and retires the prompt. The former owner keeps Can edit until you remove it.
                </InfoButton>
              </h3>
              <div className="flex flex-wrap gap-2">
                <select
                  aria-label="New owner"
                  value={owner}
                  onChange={(e) => setOwner(e.target.value)}
                  className={`${field} flex-1 min-w-0`}
                >
                  <option value="">{data.owner ? `${data.owner.name} (now)` : "No owner yet"}</option>
                  {data.people
                    .filter((p) => p.can_edit)
                    .map((p) => (
                      <option key={p.principal_id} value={p.principal_id}>
                        {p.name}
                        {p.email ? ` (${p.email})` : ""}
                      </option>
                    ))}
                </select>
                <button onClick={give} disabled={!owner || !!busy} className={btn.secondary}>
                  {spin("owner") || <UserCog size={14} />} Change owner
                </button>
              </div>
            </section>
          )}
        </div>
      )}
    </Modal>
  );
}

/** "My letters v2" -> my_letters_v2: the name the use case and its prompt get. */
const asName = (label: string) =>
  label
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^[^a-z]+|_+$/g, "")
    .slice(0, 60);

export function CloneDialog({
  name,
  version,
  outside,
  onClose,
  onCloned,
}: {
  name: string;
  version: string;
  outside: boolean;
  onClose: () => void;
  onCloned: (name: string, version: string) => void;
}) {
  const [label, setLabel] = useState(`${short(name)} copy`);
  const [records, setRecords] = useState(0);
  const [withRecords, setWithRecords] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [made, setMade] = useState<CloneResult | null>(null);
  useEffect(() => {
    if (!outside)
      api
        .cloneOptions(name)
        .then((o) => setRecords(o.records))
        .catch(() => setRecords(0));
  }, [name, outside]);
  const id = asName(label);
  async function clone() {
    setBusy(true);
    setError(null);
    try {
      const r = await api.clonePrompt(name, { version, name: id, label: label.trim(), copy_records: withRecords && records > 0 });
      if (r.records_note) setMade(r);
      else onCloned(r.name, r.version);
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  }
  if (made)
    return (
      <Modal
        title="Prompt cloned"
        onClose={() => onCloned(made.name, made.version)}
        footer={
          <button onClick={() => onCloned(made.name, made.version)} className={btn.primary}>
            Open the copy
          </button>
        }
      >
        <div className="text-sm">{made.records_note}</div>
      </Modal>
    );
  return (
    <Modal
      title={`Clone ${short(name)} version ${version}`}
      subtitle="The copy is yours. The original stays as it is."
      onClose={onClose}
      footer={
        <>
          <button onClick={onClose} className={btn.secondary}>
            Cancel
          </button>
          <button onClick={clone} disabled={busy || id.length < 3} className={btn.primary}>
            {busy ? <Loader2 size={14} className="animate-spin" /> : <Copy size={14} />} Clone prompt
          </button>
        </>
      }
    >
      <div className="space-y-3 text-sm">
        <label className="block">
          Name
          <input value={label} onChange={(e) => setLabel(e.target.value)} maxLength={60} className={`mt-1 w-full ${field}`} />
        </label>
        <div className="text-xs text-muted">
          {id.length < 3 ? (
            "At least three letters or digits, starting with a letter."
          ) : (
            <>
              Creates the use case <code>{id}</code> with this text as version 1, ready to try, evaluate and publish.
            </>
          )}
        </div>
        {records > 0 && (
          <label className="flex items-center gap-2">
            <input type="checkbox" checked={withRecords} onChange={(e) => setWithRecords(e.target.checked)} /> Copy the golden dataset too (
            {records} records)
          </label>
        )}
        {outside && (
          <div className="text-muted">
            The text and the names of its inputs and output fields are copied. Field descriptions and records are not; upload your own
            records to evaluate it.
          </div>
        )}
        <ErrorNotice error={error} compact />
      </div>
    </Modal>
  );
}
