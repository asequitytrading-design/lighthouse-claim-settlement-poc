// The council's decision on one register entry (MM11): allow (with or without conditions), reject or withdraw, always with
// a reason. Before rejecting or withdrawing, the dialog shows what uses the entry's models (GET .../impact, MM2); a model
// in use can still be withdrawn after that warning, and the dialog offers to start an upgrade first (MM3). The server
// checks everything again: nobody decides on their own proposal, and an entry changed meanwhile is refused.
import { useState } from "react";
import { ArrowRightLeft, Ban, CheckCircle2, Loader2, Undo2 } from "lucide-react";
import { api, ApiError, CouncilDecisionForm, RegisterEntry, RegisterImpact } from "../../api";
import { ImpactView, useImpact } from "../Confirm";
import { statusLabel, USE_LABEL } from "../ModelRegister";
import { btn, ErrorNotice, Modal } from "../ui";

type Choice = CouncilDecisionForm["decision"];
const input = "mt-1 w-full rounded-lg border border-line bg-bg px-3 py-1.5 text-sm";

/** What each status may become, as the server allows it. */
export function choicesFor(status: string): Choice[] {
  if (status === "proposed" || status === "to_confirm") return ["allow", "reject"];
  if (status === "allowed") return ["allow", "withdraw"];
  return [];
}

const LABEL: Record<Choice, string> = { allow: "Allow", reject: "Reject", withdraw: "Withdraw" };
const HELP: Record<Choice, string> = {
  allow: "may be used for the uses chosen; conditions are shown to everyone who uses it",
  reject: "the council says no; an edit proposes it again",
  withdraw: "no longer allowed; in enforce, nothing can call it any more",
};

export function DecisionDialog({
  entry,
  uses,
  onClose,
  onDecided,
  onUpgrade,
}: {
  entry: RegisterEntry;
  uses: string[]; // the uses this type of model can have
  onClose: () => void;
  onDecided: (announcement: string) => void;
  onUpgrade: (modelKey: string) => void;
}) {
  const choices = choicesFor(entry.status);
  const [choice, setChoice] = useState<Choice>(choices[0] ?? "allow");
  const [chosenUses, setUses] = useState<string[]>(entry.uses);
  const [conditions, setConditions] = useState(entry.conditions ?? "");
  const [review, setReview] = useState(entry.review_on ?? "");
  const [why, setWhy] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [fields, setFields] = useState<Record<string, string>>({});
  const against = choice !== "allow";
  const impact = useImpact(against ? () => api.registerImpact(entry.register_id) : undefined, choice);
  const models = (impact.impact as RegisterImpact | null)?.models ?? [];
  const inUse = models.filter((m) => m.agents || m.published_prompts);
  const name = `${entry.provider} ${entry.model} ${entry.versions}`.trim();

  const run = async () => {
    setBusy(true);
    setError(null);
    setFields({});
    try {
      const body: CouncilDecisionForm = { decision: choice, rationale: why.trim(), version: entry.valid_from ?? "" };
      if (choice === "allow") Object.assign(body, { uses: chosenUses, conditions: conditions.trim(), review_on: review });
      const done = await api.decideRegisterEntry(entry.register_id, body);
      onDecided(`${name} is ${statusLabel(done.status)}.`);
    } catch (e) {
      setBusy(false);
      if (e instanceof ApiError) {
        try {
          const d = JSON.parse(e.detail) as { fields?: Record<string, string> };
          if (d.fields) {
            setFields(d.fields);
            return;
          }
        } catch {
          /* a notice */
        }
      }
      setError(e);
    }
  };
  const Icon = choice === "allow" ? CheckCircle2 : choice === "reject" ? Ban : Undo2;
  const fieldError = (f: string) =>
    fields[f] ? (
      <span id={`decision-${f}-error`} className="block text-xs text-bad mt-1">
        {fields[f]}
      </span>
    ) : null;
  return (
    <Modal
      title={`Decide on ${name}`}
      subtitle={`Model council · ${statusLabel(entry.status)}`}
      onClose={onClose}
      wide
      footer={
        <>
          <button onClick={onClose} className={btn.secondary}>
            Cancel
          </button>
          <button
            onClick={run}
            disabled={busy || !why.trim() || (against && (impact.loading || !!impact.error))} // never past an unread warning
            className={choice === "allow" ? btn.approve : btn.reject}
          >
            {busy ? <Loader2 size={14} className="animate-spin" /> : <Icon size={14} />} {LABEL[choice]} model
          </button>
        </>
      }
    >
      <div className="text-sm space-y-3">
        <ErrorNotice error={error} compact />
        <fieldset>
          <legend className="font-medium">Decision</legend>
          <div className="mt-1 space-y-1">
            {choices.map((c) => (
              <label key={c} className="flex items-start gap-2">
                <input type="radio" name="decision" value={c} checked={choice === c} onChange={() => setChoice(c)} className="mt-1" />
                <span>
                  <span className="font-medium">{LABEL[c]}</span>
                  <span className="text-muted">, {HELP[c]}</span>
                </span>
              </label>
            ))}
          </div>
        </fieldset>
        {choice === "allow" && (
          <>
            {uses.length > 0 && (
              <fieldset aria-describedby={fields.uses ? "decision-uses-error" : undefined}>
                <legend className="font-medium">Used for</legend>
                <div className="mt-1 flex flex-wrap gap-4">
                  {uses.map((u) => (
                    <label key={u} className="inline-flex items-center gap-2">
                      <input
                        type="checkbox"
                        checked={chosenUses.includes(u)}
                        onChange={() => setUses((c) => (c.includes(u) ? c.filter((x) => x !== u) : [...c, u]))}
                      />
                      {USE_LABEL[u] ?? u}
                    </label>
                  ))}
                </div>
                {fieldError("uses")}
              </fieldset>
            )}
            <label className="block">
              Conditions <span className="text-muted">(optional; shown, not enforced)</span>
              <textarea
                value={conditions}
                onChange={(e) => setConditions(e.target.value)}
                maxLength={1000}
                rows={2}
                className={input}
                aria-describedby={fields.conditions ? "decision-conditions-error" : undefined}
              />
              {fieldError("conditions")}
            </label>
            <label className="block">
              Review on <span className="text-muted">(optional; the council looks at it again then)</span>
              <input
                type="date"
                value={review}
                onChange={(e) => setReview(e.target.value)}
                className={input}
                aria-describedby={fields.review_on ? "decision-review_on-error" : undefined}
              />
              {fieldError("review_on")}
            </label>
          </>
        )}
        {against && (
          <ImpactView check={impact}>
            <p>
              The entry becomes <b>{choice === "reject" ? "rejected" : "withdrawn"}</b>. What it allowed stays on record.
            </p>
          </ImpactView>
        )}
        {against && inUse.length > 0 && (
          <div className="flex flex-wrap items-center gap-2">
            <span>Move its prompts to another model first:</span>
            {inUse.map((m) => (
              <button key={m.key} onClick={() => onUpgrade(m.key)} className={btn.secondary}>
                <ArrowRightLeft size={14} /> Start an upgrade of {m.key}
              </button>
            ))}
          </div>
        )}
        <label className="block">
          Reason for the record
          <textarea
            value={why}
            onChange={(e) => setWhy(e.target.value)}
            maxLength={1000}
            rows={3}
            required
            className={input}
            aria-describedby={fields.rationale ? "decision-rationale-error" : undefined}
          />
          {fieldError("rationale")}
        </label>
      </div>
    </Modal>
  );
}
