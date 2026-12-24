// Model Management, Catalog: a provider's announcement that a model is deprecated or ends (MM1). The badge is seen by
// everyone who sees the catalog; the dialog is offered to people who may edit it. A notice is information: nothing is
// retired by it, also not when its cutoff has passed.
import { ReactNode, useState } from "react";
import { Loader2 } from "lucide-react";
import { api, ApiError, ModelInfo, ModelNotice, NoticeFields } from "../api";
import { ConfirmDialog } from "./Confirm";
import { Badge, btn, ErrorNotice, Modal } from "./ui";

const input = "mt-1 w-full rounded-lg border border-line bg-bg px-3 py-1.5 text-sm";
const KINDS: [string, string, string][] = [
  ["retiring", "Ends on a day", "The provider will stop serving the model on the cutoff day."],
  ["deprecated", "Deprecated", "It still answers; the provider says to choose another."],
];

/** "2027-03-31" as "31 Mar 2027", whatever the person's time zone. */
export const day = (iso: string) => {
  const [y, m, d] = iso.split("-").map(Number);
  return new Date(Date.UTC(y, m - 1, d)).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });
};

/** Only an https address becomes a link; anything else is shown as the text it is. */
const Source = ({ value }: { value: string }) =>
  /^https:\/\/\S+$/i.test(value) ? (
    <a href={value} target="_blank" rel="noopener noreferrer" className="underline">
      Announcement
    </a>
  ) : (
    <span>{value}</span>
  );

export function NoticeBadge({ notice, retired = false }: { notice: ModelNotice; retired?: boolean }) {
  const ends = notice.kind === "retiring" && notice.cutoff_on;
  const text = ends ? `${notice.ended ? "Ended" : "Ends"} ${day(notice.cutoff_on!)}` : "Deprecated";
  const title = retired
    ? "The model is retired."
    : notice.ended
      ? "The provider's cutoff has passed. The model stays in the catalog until someone retires it."
      : notice.kind === "deprecated"
        ? "The provider says to choose another model. It still answers."
        : notice.days_left != null
          ? `${notice.days_left === 1 ? "1 day" : `${notice.days_left} days`} left`
          : undefined;
  // a recommendation made earlier must not read as good once the replacement itself is going
  const later = notice.replacement_retired ? " (retired)" : notice.replacement_ends_on ? ` (ends ${day(notice.replacement_ends_on)})` : "";
  const line = [
    notice.replacement_key && `Use ${notice.replacement_key}${later}`,
    notice.kind === "deprecated" && notice.cutoff_on && `Cutoff ${day(notice.cutoff_on)}`,
  ].filter(Boolean);
  return (
    <div className="mt-1 space-y-0.5">
      <Badge tone={notice.ended && !retired ? "bad" : "warn"} title={title}>
        {text}
      </Badge>
      {(line.length > 0 || notice.source) && (
        <div className="text-xs text-muted whitespace-normal max-w-64">
          {line.join(" · ")}
          {line.length > 0 && notice.source && " · "}
          {notice.source && <Source value={notice.source} />}
        </div>
      )}
      {notice.note && (
        <div className="text-xs text-muted whitespace-normal max-w-64 line-clamp-2" title={notice.note}>
          {notice.note}
        </div>
      )}
    </div>
  );
}

/** The dialog to record, change or withdraw the notice of ``model``. ``models``: the catalog, for the replacement choice. */
export default function ModelNoticeDialog({
  model,
  models,
  onClose,
  onSaved,
}: {
  model: ModelInfo;
  models: ModelInfo[];
  onClose: () => void;
  onSaved: (message: string) => void;
}) {
  const now = model.notice;
  const suggested = !now && model.register_retires_on ? model.register_retires_on : null; // the register says it ends (MM8)
  const [form, setForm] = useState({
    kind: now?.kind ?? "retiring",
    cutoff_on: now?.cutoff_on ?? suggested ?? "",
    replacement_key: now?.replacement_key ?? "",
    source: now?.source ?? "",
    note: now?.note ?? "",
  });
  const [fields, setFields] = useState<Record<string, string>>({});
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const [withdrawing, setWithdrawing] = useState(false);
  const set = (key: keyof typeof form, value: string) => {
    setForm((f) => ({ ...f, [key]: value }));
    setFields(({ [key]: _, ...rest }) => rest);
  };
  // the server decides (MM-D9); the list only leaves out what it would refuse. A model that answers is not replaced by one
  // of the judge's family (a judge must not score its own family's answers).
  const judgeFamily = models.find((m) => m.default_judge)?.family ?? null;
  const choices = models.filter(
    (m) =>
      m.in_catalog &&
      m.key !== model.key &&
      m.task === model.task &&
      ["approved", "candidate"].includes(m.status) &&
      !m.notice && // any notice of its own, deprecated or ending (MM-D9)
      !(model.roles.includes("app") && judgeFamily && m.family === judgeFamily),
  );
  const save = async () => {
    setBusy(true);
    setError(null);
    setFields({});
    const body: NoticeFields = {
      kind: form.kind,
      cutoff_on: form.cutoff_on || null,
      replacement_key: form.replacement_key || null,
      source: form.source.trim() || null,
      note: form.note.trim() || null,
    };
    try {
      await api.recordModelNotice(model.key, body);
      onSaved(`The notice of ${model.key} was ${now ? "saved" : "recorded"}`);
    } catch (e) {
      setBusy(false);
      if (e instanceof ApiError) {
        try {
          const d = JSON.parse(e.detail);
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
  if (withdrawing)
    return (
      <ConfirmDialog
        title={`Withdraw the notice of ${model.key}?`}
        subtitle="Model notice"
        action="Withdraw notice"
        check={() => api.modelNoticeImpact(model.key)}
        onClose={() => setWithdrawing(false)}
        onConfirm={() => api.withdrawModelNotice(model.key).then(() => onSaved(`The notice of ${model.key} was withdrawn`))}
      >
        <p>The notice is no longer shown. Use this when the provider took the announcement back or it was recorded by mistake.</p>
      </ConfirmDialog>
    );
  const row = (label: string, key: keyof typeof form, control: (id: string, note?: string) => ReactNode, help?: string) => {
    const id = `notice-${key}`,
      wrong = fields[key];
    return (
      <div>
        <label htmlFor={id} className="text-sm font-medium">
          {label}
        </label>
        {control(id, wrong || help ? `${id}-note` : undefined)}
        {wrong ? (
          <p id={`${id}-note`} role="alert" className="text-xs text-bad mt-1">
            {label} {wrong}.
          </p>
        ) : (
          help && (
            <p id={`${id}-note`} className="text-xs text-muted mt-1">
              {help}
            </p>
          )
        )}
      </div>
    );
  };
  return (
    <Modal
      title={`${now ? "Edit" : "Record"} the notice of ${model.key}`}
      subtitle="Model notice"
      onClose={onClose}
      footer={
        <>
          {now && (
            <button onClick={() => setWithdrawing(true)} disabled={busy} className={`${btn.secondary} mr-auto`}>
              Withdraw notice
            </button>
          )}
          <button onClick={onClose} disabled={busy} className={btn.secondary}>
            Cancel
          </button>
          <button onClick={save} disabled={busy} className={btn.primary}>
            {busy && <Loader2 size={14} className="animate-spin" />} Save notice
          </button>
        </>
      }
    >
      <div className="space-y-4">
        {suggested && (
          <p role="status" className="rounded-lg border border-line bg-sunken/60 px-3 py-2 text-sm">
            The register says this model ends on {day(suggested)}. Check it and save it as a notice.
          </p>
        )}
        <fieldset>
          <legend className="text-sm font-medium">What the provider announced</legend>
          <div className="mt-2 space-y-2 text-sm">
            {KINDS.map(([value, label, help]) => (
              <label key={value} className="flex items-start gap-2">
                <input
                  type="radio"
                  name="notice-kind"
                  value={value}
                  checked={form.kind === value}
                  onChange={() => set("kind", value)}
                  className="mt-1"
                />
                <span>
                  {label}
                  <span className="block text-xs text-muted">{help}</span>
                </span>
              </label>
            ))}
          </div>
          {fields.kind && (
            <p role="alert" className="text-xs text-bad mt-1">
              Announcement {fields.kind}.
            </p>
          )}
        </fieldset>
        {row(
          "Cutoff day",
          "cutoff_on",
          (id, note) => (
            <input
              id={id}
              type="date"
              aria-describedby={note}
              aria-invalid={!!fields.cutoff_on}
              value={form.cutoff_on}
              onChange={(e) => set("cutoff_on", e.target.value)}
              className={input}
            />
          ),
          form.kind === "retiring" ? "Required: the day the model ends." : "Optional.",
        )}
        {row(
          "Replacement",
          "replacement_key",
          (id, note) => (
            <select
              id={id}
              aria-describedby={note}
              aria-invalid={!!fields.replacement_key}
              value={form.replacement_key}
              onChange={(e) => set("replacement_key", e.target.value)}
              className={input}
            >
              <option value="">None named</option>
              {form.replacement_key && !choices.some((m) => m.key === form.replacement_key) && (
                <option value={form.replacement_key}>{form.replacement_key}</option>
              )}
              {choices.map((m) => (
                <option key={m.key} value={m.key}>
                  {m.key}
                </option>
              ))}
            </select>
          ),
          "Approved or candidate models that do not end themselves; for a model that answers, not of the judge's family.",
        )}
        {row(
          "Source",
          "source",
          (id, note) => (
            <input
              id={id}
              aria-describedby={note}
              aria-invalid={!!fields.source}
              value={form.source}
              maxLength={300}
              onChange={(e) => set("source", e.target.value)}
              className={input}
            />
          ),
          "Where it was announced: a few words, or an address that starts with https://.",
        )}
        {row("Note", "note", (id) => (
          <textarea id={id} rows={2} maxLength={500} value={form.note} onChange={(e) => set("note", e.target.value)} className={input} />
        ))}
        {now?.edited_by && <p className="text-xs text-muted">Last saved by {now.edited_by}.</p>}
        <ErrorNotice error={error} compact />
      </div>
    </Modal>
  );
}
