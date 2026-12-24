import { Loader2, Plus } from "lucide-react";
import { useState } from "react";
import { access, Org } from "../../api";
import { btn, ErrorNotice, Modal } from "../ui";
import { NAME_RULE } from "./shared";

export function RenameOrg({ org, onClose, onDone }: { org: Org; onClose: () => void; onDone: () => void }) {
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

export function CreateOrg({ onClose, onDone }: { onClose: () => void; onDone: () => void }) {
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
