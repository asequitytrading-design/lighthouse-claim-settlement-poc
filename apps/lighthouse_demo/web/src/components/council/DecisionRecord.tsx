// A printable summary of one decision for the council's records (MM11): who decided what, why and when, on which entry.
// Only the record is printed (the print rule in index.css hides the rest of the page).
import { createPortal } from "react-dom";
import { Printer } from "lucide-react";
import { fmt, RegisterDecision } from "../../api";
import { PRODUCT } from "../../brand";
import { USE_LABEL } from "../ModelRegister";
import { btn, Modal } from "../ui";

export function DecisionRecord({ decision, onClose }: { decision: RegisterDecision; onClose: () => void }) {
  const seen = decision.as_decided; // the entry as it was decided, never as it is now (review of #279)
  const model = seen ? `${seen.provider} ${seen.model} ${seen.versions}`.trim() : "not in the history";
  const rows: [string, string][] = [
    ["Model", model],
    ["Type", seen?.type ?? "–"],
    ["Platforms", seen ? seen.platforms.join(", ") || "any" : "–"],
    ["Decision", decision.decision],
    ["Used for", decision.uses.map((u) => USE_LABEL[u] ?? u).join(", ") || "–"],
    ["Conditions", decision.conditions ?? "–"],
    ["Review on", decision.review_on ?? "–"],
    ["Reason", decision.rationale ?? "–"],
    ["Approval reference", decision.reference ?? "–"],
    ["Decided by", decision.decided_by],
    ["Decided at", fmt.when(decision.decided_at)],
    ["Made", decision.source === "csv" ? "imported from a file" : "in the app"],
    ["Record", decision.decision_id],
  ];
  return (
    <Modal
      title="Decision of the model council"
      subtitle={model}
      onClose={onClose}
      footer={
        <>
          <button onClick={onClose} className={btn.secondary}>
            Close
          </button>
          <button onClick={() => window.print()} className={btn.primary}>
            <Printer size={14} /> Print
          </button>
        </>
      }
    >
      <Fields rows={rows} />
      {createPortal(
        <div className="print-record hidden text-sm">
          <h1 className="text-base font-semibold mb-1">{PRODUCT}: decision of the model council</h1>
          <p className="mb-3">{model}</p>
          <Fields rows={rows} />
        </div>,
        document.body,
      )}
    </Modal>
  );
}

function Fields({ rows }: { rows: [string, string][] }) {
  return (
    <dl className="grid grid-cols-[10rem_1fr] gap-x-4 gap-y-1.5 text-sm">
      {rows.map(([k, v]) => (
        <div key={k} className="contents">
          <dt className="text-muted">{k}</dt>
          <dd className="whitespace-pre-wrap break-words">{v}</dd>
        </div>
      ))}
    </dl>
  );
}
