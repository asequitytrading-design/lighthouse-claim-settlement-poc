// One model on the council's page (MM11): its register entry, the decisions on it (each printable for the records) and its
// history, with *Decide* for council members. Auditors and everyone else who may see the register read it only.
import { useEffect, useState } from "react";
import { ArrowLeft, Gavel, Printer } from "lucide-react";
import { api, fmt, RegisterDecision, RegisterDetail } from "../../api";
import { announce } from "../a11y";
import { day } from "../ModelNotice";
import { statusLabel, STATUS_HELP, TONE, USE_LABEL } from "../ModelRegister";
import { Card } from "../Page";
import { Badge, btn, Empty, ErrorNotice, IconButton } from "../ui";
import { choicesFor, DecisionDialog } from "./DecisionDialog";
import { DecisionRecord } from "./DecisionRecord";

const USES_OF_TYPE: Record<string, string[]> = { chat: ["app", "judge"], embeddings: ["embedding"], speech: [], other: [] };

export function CouncilEntry({ id, onBack, onUpgrade }: { id: string; onBack: () => void; onUpgrade: (modelKey: string) => void }) {
  const [detail, setDetail] = useState<RegisterDetail | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [deciding, setDeciding] = useState(false);
  const [printing, setPrinting] = useState<RegisterDecision | null>(null);
  const [read, setRead] = useState(0); // read again after a decision
  useEffect(() => {
    let current = true;
    api
      .modelRegisterEntry(id)
      .then((d) => current && (setDetail(d), setError(null)))
      .catch((e) => current && setError(e));
    return () => {
      current = false;
    };
  }, [id, read]);
  const e = detail?.entry;
  const canDecide = !!detail?.can_decide;
  const name = e ? `${e.provider} ${e.model} ${e.versions}`.trim() : "";
  return (
    <>
      <button onClick={onBack} className={btn.back}>
        <ArrowLeft size={15} /> Council
      </button>
      <ErrorNotice error={error} className="mt-3" />
      {e && detail && (
        <div className="space-y-3 mt-3">
          <Card className="p-4">
            <div className="flex flex-wrap items-center gap-3">
              <h2 className="font-medium">{name}</h2>
              <Badge tone={TONE[e.status]} title={STATUS_HELP[e.status]}>
                {statusLabel(e.status)}
              </Badge>
              {e.review_overdue && <Badge tone="warn">Review overdue</Badge>}
              {canDecide && choicesFor(e.status).length > 0 && (
                <span className="ml-auto">
                  <button onClick={() => setDeciding(true)} className={btn.primary}>
                    <Gavel size={14} /> Decide
                  </button>
                </span>
              )}
            </div>
            <dl className="grid md:grid-cols-3 gap-x-6 gap-y-2 mt-3 text-sm">
              {(
                [
                  ["Type", e.type],
                  ["Platforms", e.platforms.join(", ") || "any"],
                  ["Used for", e.uses.map((u) => USE_LABEL[u] ?? u).join(", ") || "none"],
                  ["Released", e.released_on ? day(e.released_on) : "–"],
                  ["Retires", e.retires_on ? day(e.retires_on) : "not announced"],
                  ["Review", e.review_on ? day(e.review_on) : "–"],
                  ["Approval reference", e.reference ?? "–"],
                  ["Conditions", e.conditions ?? "–"],
                  ["Proposed or last saved by", e.proposed_by ?? "–"],
                ] as [string, string][]
              ).map(([k, v]) => (
                <div key={k}>
                  <dt className="text-xs text-muted">{k}</dt>
                  <dd className="break-words">{v}</dd>
                </div>
              ))}
            </dl>
          </Card>
          <Card className="overflow-hidden">
            <h3 className="px-4 pt-3 text-sm font-medium">Decisions</h3>
            {detail.decisions.length === 0 ? (
              <Empty>The model council has not decided on this entry yet.</Empty>
            ) : (
              <table className="w-full text-sm mt-2">
                <thead className="text-xs text-muted">
                  <tr>
                    {["Decision", "When", "By", "Used for", "Reason"].map((h) => (
                      <th key={h} className="px-3 py-2 text-left font-medium">
                        {h}
                      </th>
                    ))}
                    <th className="px-3 py-2 text-left font-medium">Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {detail.decisions.map((d) => (
                    <tr key={d.decision_id} className="border-t border-line align-top">
                      <td className="px-3 py-2">{d.decision}</td>
                      <td className="px-3 py-2 whitespace-nowrap">{fmt.when(d.decided_at)}</td>
                      <td className="px-3 py-2">{d.decided_by}</td>
                      <td className="px-3 py-2">{d.uses.map((u) => USE_LABEL[u] ?? u).join(", ") || "–"}</td>
                      <td className="px-3 py-2 break-words">{d.rationale ?? "–"}</td>
                      <td className="px-3 py-2">
                        <IconButton
                          icon={Printer}
                          label={`Print the decision of ${fmt.when(d.decided_at)}`}
                          tip="Print"
                          onClick={() => setPrinting(d)}
                        />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </Card>
          <Card className="overflow-hidden">
            <h3 className="px-4 pt-3 text-sm font-medium">History of the entry</h3>
            <table className="w-full text-sm mt-2">
              <thead className="text-xs text-muted">
                <tr>
                  {["Saved", "By", "Status", "Versions", "Used for", "Conditions"].map((h) => (
                    <th key={h} className="px-3 py-2 text-left font-medium">
                      {h}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {detail.history.map((h, i) => (
                  <tr key={`${h.valid_from}-${i}`} className="border-t border-line align-top">
                    <td className="px-3 py-2 whitespace-nowrap">{fmt.when(h.valid_from)}</td>
                    <td className="px-3 py-2">{h.proposed_by ?? "–"}</td>
                    <td className="px-3 py-2">
                      <Badge tone={TONE[h.status]}>{statusLabel(h.status)}</Badge>
                    </td>
                    <td className="px-3 py-2">{h.versions || "no version"}</td>
                    <td className="px-3 py-2">{h.uses.map((u) => USE_LABEL[u] ?? u).join(", ") || "none"}</td>
                    <td className="px-3 py-2 break-words">{h.conditions ?? "–"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </Card>
        </div>
      )}
      {deciding && e && (
        <DecisionDialog
          entry={e}
          uses={USES_OF_TYPE[e.type] ?? []}
          onClose={() => {
            setDeciding(false);
            setRead((n) => n + 1); // read it again: after "changed while you were deciding" the next try sends what it says now
          }}
          onUpgrade={onUpgrade}
          onDecided={(text) => {
            setDeciding(false);
            setRead((n) => n + 1);
            announce(text);
          }}
        />
      )}
      {printing && <DecisionRecord decision={printing} onClose={() => setPrinting(null)} />}
    </>
  );
}
