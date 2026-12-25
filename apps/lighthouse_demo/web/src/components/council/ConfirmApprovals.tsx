// Confirm many approvals imported from a file at once (MM11, MG-D7), with one reason for the record. The server answers
// per entry: confirmed, no longer waiting (decided meanwhile), the person's own proposal, or gone; the dialog says so.
import { useState } from "react";
import { CheckCheck, Loader2 } from "lucide-react";
import { api, CouncilConfirmResult, RegisterEntry } from "../../api";
import { btn, ErrorNotice, Modal } from "../ui";

const OUTCOME: Record<string, string> = {
  confirmed: "confirmed",
  no_longer_waiting: "no longer waiting: decided meanwhile",
  changed_meanwhile: "not confirmed: changed meanwhile, look at it again",
  own_proposal: "not confirmed: your own proposal, another member decides",
  not_found: "no longer in the register",
};

export function ConfirmApprovals({
  entries,
  onClose,
  onDone,
}: {
  entries: RegisterEntry[];
  onClose: () => void;
  onDone: (announcement: string) => void;
}) {
  const [why, setWhy] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [result, setResult] = useState<CouncilConfirmResult | null>(null);
  const run = async () => {
    setBusy(true);
    setError(null);
    try {
      setResult(
        await api.confirmApprovals(
          entries.map((e) => ({ register_id: e.register_id, version: e.valid_from ?? "" })),
          why.trim(),
        ),
      );
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  };
  const summary = result ? `${result.confirmed} of ${result.results.length} approvals confirmed.` : "";
  return (
    <Modal
      title={result ? "Approvals confirmed" : `Confirm ${entries.length} ${entries.length === 1 ? "approval" : "approvals"}?`}
      subtitle="Model council"
      onClose={result ? () => onDone(summary) : onClose}
      footer={
        result ? (
          <button onClick={() => onDone(summary)} className={btn.primary}>
            Done
          </button>
        ) : (
          <>
            <button onClick={onClose} className={btn.secondary}>
              Cancel
            </button>
            <button onClick={run} disabled={busy || !why.trim()} className={btn.approve}>
              {busy ? <Loader2 size={14} className="animate-spin" /> : <CheckCheck size={14} />} Confirm approvals
            </button>
          </>
        )
      }
    >
      <div className="text-sm space-y-3">
        <ErrorNotice error={error} compact />
        {result ? (
          <>
            <p role="status">{summary}</p>
            <ul className="space-y-1">
              {result.results.map((r) => (
                <li key={r.register_id}>
                  <span className="font-medium">{r.label || r.register_id}</span>: {OUTCOME[r.outcome] ?? r.outcome}
                </li>
              ))}
            </ul>
          </>
        ) : (
          <>
            <p>
              Each becomes <b>allowed</b> for the uses, conditions and review date it was imported with. The record keeps your name, the
              time and the reason below.
            </p>
            <ul className="list-disc ml-5">
              {entries.map((e) => (
                <li key={e.register_id}>
                  {e.provider} {e.model} {e.versions}
                  {e.reference ? ` (approval ${e.reference})` : ""}
                </li>
              ))}
            </ul>
            <label className="block">
              Reason for the record
              <textarea
                value={why}
                onChange={(e) => setWhy(e.target.value)}
                maxLength={1000}
                rows={3}
                required
                className="mt-1 w-full rounded-lg border border-line bg-bg px-3 py-1.5"
              />
            </label>
          </>
        )}
      </div>
    </Modal>
  );
}
