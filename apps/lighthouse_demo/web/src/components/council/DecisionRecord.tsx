// A printable summary of one decision for the council's records (MM11): who decided what, why and when, on which entry.
// Only the record is printed (the print rule in index.css hides the rest of the page).
import { Printer } from "lucide-react";
import { fmt, RegisterDecision, RegisterEntry } from "../../api";
import { PRODUCT } from "../../brand";
import { USE_LABEL } from "../ModelRegister";
import { btn, Modal } from "../ui";

export function DecisionRecord({ entry, decision, onClose }: { entry: RegisterEntry; decision: RegisterDecision; onClose: () => void }) {
  const rows: [string, string][] = [
    ["Model", `${entry.provider} ${entry.model} ${entry.versions}`.trim()],
    ["Type", entry.type],
    ["Platforms", entry.platforms.join(", ") || "any"],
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
      subtitle={`${entry.provider} ${entry.model} ${entry.versions}`.trim()}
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
      <div className="print-record text-sm">
        <h2 className="hidden print:block text-base font-semibold mb-2">{PRODUCT}: decision of the model council</h2>
        <dl className="grid grid-cols-[10rem_1fr] gap-x-4 gap-y-1.5">
          {rows.map(([k, v]) => (
            <div key={k} className="contents">
              <dt className="text-muted">{k}</dt>
              <dd className="whitespace-pre-wrap break-words">{v}</dd>
            </div>
          ))}
        </dl>
      </div>
    </Modal>
  );
}
