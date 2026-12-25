// Model Management, Register: which models may be used (MM8, MG-D1 to MG-D6). People of Platform Team propose and edit
// entries; the model council decides (MM11). What is enforced is checked where a model is offered and called, in the
// mode the deployment chose (off, warn, enforce). The server checks every field again and says what is wrong per field.
import { ReactNode, useEffect, useState } from "react";
import {
  ArrowLeft,
  CheckCircle2,
  ClipboardCheck,
  Download,
  FileUp,
  History,
  Loader2,
  Pencil,
  Plus,
  Search,
  Timer,
  ListChecks,
  Library,
} from "lucide-react";
import { api, ApiError, fmt, RegisterDetail, RegisterEntry, RegisterFields, RegisterList } from "../api";
import { announce } from "./a11y";
import { day } from "./ModelNotice";
import { Card } from "./Page";
import { AssessEntry, Scorecard } from "./ModelAssessment";
import { RegisterImport } from "./RegisterImport";
import { Badge, btn, Empty, ErrorNotice, IconButton, Pagination, Stat, usePageState } from "./ui";

const input = "mt-1 w-full rounded-lg border border-line bg-bg px-3 py-1.5 text-sm";
export const TONE: Record<string, string> = { allowed: "ok", proposed: "accent", to_confirm: "warn", rejected: "bad", withdrawn: "muted" };
// to_confirm: an approval made before the model was added, imported from a file; the council confirms it (MM9, MG-D7)
const STATUS_LABEL: Record<string, string> = { to_confirm: "approval to confirm" };
export const statusLabel = (s: string) => STATUS_LABEL[s] ?? s;
export const STATUS_HELP: Record<string, string> = {
  allowed: "may be used for the uses shown",
  proposed: "waits for the model council",
  to_confirm: "approved before, imported from a file; waits for the model council to confirm it",
  rejected: "the council said no",
  withdrawn: "no longer allowed",
};
export const USE_LABEL: Record<string, string> = { app: "Answers", judge: "Judging evaluations", embedding: "Embeddings" };
const MODE_TEXT: Record<string, string> = {
  off: "Checking is off: every model can be used.",
  warn: "Checking is on in warning mode: a model that is not allowed is shown and logged, and not stopped.",
  enforce: "Checking is on: a model that is not allowed cannot be chosen or called.",
};

const BLANK: Form = {
  provider: "",
  model: "",
  versions: "",
  platforms: "",
  type: "chat",
  uses: ["app"],
  released_on: "",
  retires_on: "",
  review_on: "",
  reference: "",
  conditions: "",
  note: "",
};
type Form = Omit<RegisterFields, "platforms" | "released_on" | "retires_on" | "review_on" | "reference" | "conditions" | "note"> & {
  platforms: string;
  released_on: string;
  retires_on: string;
  review_on: string;
  reference: string;
  conditions: string;
  note: string;
};
const toForm = (e: RegisterEntry): Form => ({
  provider: e.provider,
  model: e.model,
  versions: e.versions,
  platforms: e.platforms.join(", "),
  type: e.type,
  uses: e.uses,
  released_on: e.released_on ?? "",
  retires_on: e.retires_on ?? "",
  review_on: e.review_on ?? "",
  reference: e.reference ?? "",
  conditions: e.conditions ?? "",
  note: e.note ?? "",
});

export default function ModelRegisterTab({ route, onRoute }: { route: string[]; onRoute: (parts: string[]) => void }) {
  const [list, setList] = useState<RegisterList | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [q, setQ] = useState("");
  const [status, setStatus] = useState("");
  const [provider, setProvider] = useState("");
  const [saved, setSaved] = useState(0); // counts saves, so the list is read again after one
  const [importing, setImporting] = useState(false);
  const { page, size, setPage, setSize, offset } = usePageState([q, status, provider]);
  useEffect(() => {
    if (route[0]) return; // a form or a history is open: the list is read when it closes
    let current = true;
    const wait = setTimeout(
      () =>
        api
          .modelRegister(size, offset, { q: q.trim(), status, provider })
          .then((l) => {
            if (!current) return;
            setList(l);
            setError(null);
          })
          .catch((e) => current && setError(e)),
      q ? 250 : 0,
    );
    return () => {
      current = false;
      clearTimeout(wait);
    };
  }, [size, offset, q, status, provider, saved, route[0]]); // eslint-disable-line react-hooks/exhaustive-deps

  if (route[0] === "new" || route[0] === "edit")
    return (
      <RegisterForm
        id={route[0] === "edit" ? route[1] : undefined}
        types={list?.form}
        onBack={() => onRoute(["register"])}
        onSaved={(message) => {
          setSaved((n) => n + 1);
          announce(message);
          onRoute(["register"]);
        }}
      />
    );
  if (route[0] === "assess" && route[1]) return <AssessEntry id={route[1]} onRoute={onRoute} />;
  if (route[0] === "assessment" && route[1]) return <Scorecard id={route[1]} onRoute={onRoute} />;
  if (route[0] === "history" && route[1])
    return <RegisterHistory id={route[1]} onBack={() => onRoute(["register"])} onEdit={(id) => onRoute(["register", "edit", id])} />;

  const counts = list?.counts;
  return (
    <>
      <ErrorNotice error={error} />
      {list && (
        <>
          <div className="grid grid-cols-2 md:grid-cols-4 gap-3 mb-3">
            <Stat
              icon={CheckCircle2}
              label="Allowed"
              value={counts?.allowed ?? 0}
              tone={counts?.allowed ? "ok" : undefined}
              note="May be used"
            />
            <Stat
              icon={ListChecks}
              label="Waiting for the council"
              value={(counts?.proposed ?? 0) + (counts?.to_confirm ?? 0)}
              tone={counts?.proposed || counts?.to_confirm ? "accent" : undefined}
              note={counts?.to_confirm ? `${counts.to_confirm} approvals to confirm` : "Proposed"}
              onClick={() => setStatus(status === "waiting" ? "" : "waiting")}
            />
            <Stat
              icon={Timer}
              label="Review overdue"
              value={counts?.review_overdue ?? 0}
              tone={counts?.review_overdue ? "warn" : undefined}
              note="Still allowed"
            />
            <Stat
              icon={Library}
              label="Entries"
              value={counts?.all ?? 0}
              note={`${list.providers.length} ${list.providers.length === 1 ? "provider" : "providers"}`}
            />
          </div>
          <div role="status" className="mb-3 rounded-lg border border-line bg-sunken/60 px-3 py-2 text-sm">
            {MODE_TEXT[list.mode] ?? list.mode}
          </div>
        </>
      )}
      {list == null && error == null && <Card className="p-4 text-sm text-muted">Loading the register…</Card>}
      {list && (
        <Card className="overflow-hidden">
          <div className="px-4 pt-3 pb-2 flex flex-wrap items-center gap-3 text-sm">
            <label className="relative">
              <span className="sr-only">Search the register</span>
              <Search size={14} className="absolute left-2.5 top-1/2 -translate-y-1/2 text-muted" aria-hidden />
              <input
                value={q}
                onChange={(e) => setQ(e.target.value)}
                placeholder="Search provider, model, reference"
                className="rounded-lg border border-line bg-bg pl-8 pr-3 py-1.5 text-sm w-72"
              />
            </label>
            <label>
              <span className="sr-only">Status</span>
              <select
                value={status}
                onChange={(e) => setStatus(e.target.value)}
                className="rounded-lg border border-line bg-bg px-2 py-1.5 text-sm"
              >
                <option value="">Every status</option>
                <option value="waiting">waiting for the council</option>
                {list.form.statuses.map((s) => (
                  <option key={s} value={s}>
                    {statusLabel(s)}
                  </option>
                ))}
              </select>
            </label>
            <label>
              <span className="sr-only">Provider</span>
              <select
                value={provider}
                onChange={(e) => setProvider(e.target.value)}
                className="rounded-lg border border-line bg-bg px-2 py-1.5 text-sm"
              >
                <option value="">Every provider</option>
                {list.providers.map((p) => (
                  <option key={p} value={p}>
                    {p}
                  </option>
                ))}
              </select>
            </label>
            <span className="ml-auto flex flex-wrap gap-2">
              <a href="/api/platform/model-register/export" download="model-register.csv" className={`${btn.secondary} !inline-flex`}>
                <Download size={14} /> Export
              </a>
              {list.can_edit && (
                <>
                  <button onClick={() => setImporting(true)} className={btn.secondary}>
                    <FileUp size={14} /> Import
                  </button>
                  <button onClick={() => onRoute(["register", "new"])} className={btn.primary}>
                    <Plus size={14} /> Propose model
                  </button>
                </>
              )}
            </span>
          </div>
          {list.entries.length === 0 ? (
            <Empty>{list.total === 0 && !q && !status && !provider ? "The register has no entries yet." : "No entry matches."}</Empty>
          ) : (
            <div className="overflow-x-auto scrollbar-thin">
              <table className="w-full text-sm">
                <thead className="text-xs text-muted">
                  <tr>
                    {["Model", "Versions", "Platforms", "Used for", "Status", "Review", "Retires"].map((h) => (
                      <th key={h} className="px-3 py-2 text-left font-medium">
                        {h}
                      </th>
                    ))}
                    <th className="px-3 py-2 text-left font-medium">Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {list.entries.map((e) => (
                    <tr key={e.register_id} className="border-t border-line align-top">
                      <td className="px-3 py-2">
                        <div className="font-medium">{e.model}</div>
                        <div className="text-xs text-muted">
                          {e.provider} · {e.type}
                        </div>
                      </td>
                      <td className="px-3 py-2 whitespace-nowrap">{e.versions || <span className="text-muted">no version</span>}</td>
                      <td className="px-3 py-2">{e.platforms.length ? e.platforms.join(", ") : <span className="text-muted">any</span>}</td>
                      <td className="px-3 py-2">
                        {e.uses.length ? e.uses.map((u) => USE_LABEL[u] ?? u).join(", ") : <span className="text-muted">none</span>}
                      </td>
                      <td className="px-3 py-2 whitespace-nowrap">
                        <Badge tone={TONE[e.status]} title={STATUS_HELP[e.status]}>
                          {statusLabel(e.status)}
                        </Badge>
                      </td>
                      <td className="px-3 py-2 whitespace-nowrap">
                        {e.review_on ? day(e.review_on) : <span className="text-muted">–</span>}
                        {e.review_overdue && (
                          <div>
                            <Badge tone="warn" title="The review date has passed. The model is still allowed until the council decides.">
                              Review overdue
                            </Badge>
                          </div>
                        )}
                      </td>
                      <td className="px-3 py-2 whitespace-nowrap">
                        {e.retires_on ? day(e.retires_on) : <span className="text-muted">–</span>}
                      </td>
                      <td className="px-3 py-2 whitespace-nowrap">
                        <IconButton
                          icon={History}
                          label={`History of ${e.model} ${e.versions}`.trim()}
                          tip="History"
                          onClick={() => onRoute(["register", "history", e.register_id])}
                        />
                        <IconButton
                          icon={ClipboardCheck}
                          label={`Assess ${e.model} ${e.versions}`.trim()}
                          tip="Assess"
                          onClick={() => onRoute(["register", "assess", e.register_id])}
                        />
                        {list.can_edit && (
                          <IconButton
                            icon={Pencil}
                            label={`Edit ${e.model} ${e.versions}`.trim()}
                            tip="Edit"
                            onClick={() => onRoute(["register", "edit", e.register_id])}
                          />
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          <Pagination total={list.total} page={page} size={size} onPage={setPage} onSize={setSize} />
        </Card>
      )}
      {importing && (
        <RegisterImport
          onClose={() => setImporting(false)}
          onDone={(text) => {
            setImporting(false);
            setSaved((n) => n + 1);
            announce(text);
          }}
        />
      )}
    </>
  );
}

// ---------------------------------------------------------------------------------------- propose and edit
function RegisterForm({
  id,
  types,
  onBack,
  onSaved,
}: {
  id?: string;
  types?: RegisterList["form"];
  onBack: () => void;
  onSaved: (message: string) => void;
}) {
  const [form, setForm] = useState<Form | null>(id ? null : BLANK);
  const [status, setStatus] = useState<string>("proposed");
  const [fields, setFields] = useState<Record<string, string>>({});
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const [options, setOptions] = useState(types ?? null);
  useEffect(() => {
    if (!id) return;
    api
      .modelRegisterEntry(id)
      .then((d) => {
        setForm(toForm(d.entry));
        setStatus(d.entry.status);
      })
      .catch(setError);
  }, [id]);
  useEffect(() => {
    if (!options)
      api
        .modelRegister(1, 0)
        .then((l) => setOptions(l.form))
        .catch(setError);
  }, [options]);
  if (!form || !options)
    return (
      <>
        <button onClick={onBack} className={btn.back}>
          <ArrowLeft size={15} /> Register
        </button>
        <ErrorNotice error={error} className="mt-3" />
        {!error && <Card className="p-4 mt-3 text-sm text-muted">Loading…</Card>}
      </>
    );
  const set = <K extends keyof Form>(key: K, value: Form[K]) => {
    setForm((f) => (f ? { ...f, [key]: value } : f));
    setFields(({ [key]: _, ...rest }) => rest);
  };
  const usable = options.uses_of_type[form.type] ?? [];
  const setType = (type: string) => {
    setForm((f) => (f ? { ...f, type, uses: (options.uses_of_type[type] ?? []).slice(0, 1) } : f));
    setFields(({ type: _t, uses: _u, ...rest }) => rest);
  };
  const save = async () => {
    setBusy(true);
    setError(null);
    setFields({});
    const text = (v: string) => v.trim() || null;
    const body: RegisterFields = {
      provider: form.provider,
      model: form.model,
      versions: form.versions,
      platforms: form.platforms
        .split(",")
        .map((p) => p.trim())
        .filter(Boolean),
      type: form.type,
      uses: form.uses,
      released_on: text(form.released_on),
      retires_on: text(form.retires_on),
      review_on: text(form.review_on),
      reference: text(form.reference),
      conditions: text(form.conditions),
      note: text(form.note),
    };
    try {
      const done = id ? await api.editRegisterEntry(id, body) : await api.proposeRegisterEntry(body);
      onSaved(
        !done.changed
          ? "Nothing changed"
          : done.reset
            ? "Saved. The entry waits for the model council again"
            : id
              ? "The entry was saved"
              : "The model was proposed. It waits for the model council",
      );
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
  const row = (label: string, key: keyof Form, control: (domId: string, note?: string) => ReactNode, help?: string) => {
    const domId = `register-${key}`,
      wrong = fields[key];
    return (
      <div>
        <label htmlFor={domId} className="text-sm font-medium">
          {label}
        </label>
        {control(domId, wrong || help ? `${domId}-note` : undefined)}
        {wrong ? (
          <p id={`${domId}-note`} role="alert" className="text-xs text-bad mt-1">
            {label} {wrong}.
          </p>
        ) : (
          help && (
            <p id={`${domId}-note`} className="text-xs text-muted mt-1">
              {help}
            </p>
          )
        )}
      </div>
    );
  };
  const text = (label: string, key: "provider" | "model" | "versions" | "platforms" | "reference", help?: string, placeholder?: string) =>
    row(
      label,
      key,
      (domId, note) => (
        <input
          id={domId}
          aria-describedby={note}
          aria-invalid={!!fields[key]}
          value={form[key]}
          placeholder={placeholder}
          onChange={(e) => set(key, e.target.value)}
          className={input}
        />
      ),
      help,
    );
  const date = (label: string, key: "released_on" | "retires_on" | "review_on", help?: string) =>
    row(
      label,
      key,
      (domId, note) => (
        <input
          id={domId}
          type="date"
          aria-describedby={note}
          aria-invalid={!!fields[key]}
          value={form[key]}
          onChange={(e) => set(key, e.target.value)}
          className={input}
        />
      ),
      help,
    );
  return (
    <>
      <button onClick={onBack} className={btn.back}>
        <ArrowLeft size={15} /> Register
      </button>
      <Card className="p-4 mt-3 max-w-4xl">
        <h2 className="font-medium">{id ? `Edit ${form.provider} ${form.model}` : "Propose a model"}</h2>
        <p className="text-xs text-muted mt-0.5">
          {id
            ? `Status: ${statusLabel(status)}, ${STATUS_HELP[status]}. Changing the provider, model, versions, platforms, type, uses, conditions or review date of an allowed entry sends it back to the council.`
            : "A proposal waits for the model council. Nobody decides on their own proposal."}
        </p>
        <div className="grid md:grid-cols-2 gap-x-6 gap-y-4 mt-4">
          {text("Provider", "provider", "Who makes the model.")}
          {text("Model", "model", "A model name or a family, such as Qwen.")}
          {text("Versions", "versions", "Empty: no version. Exactly 4.6, a range 4.5-4.8, or every one of a family: 6.x.", "4.5-4.8")}
          {text("Platforms", "platforms", "Where it may run, separated by commas. Empty: anywhere.", "local, bedrock")}
          {row("Type", "type", (domId, note) => (
            <select id={domId} aria-describedby={note} value={form.type} onChange={(e) => setType(e.target.value)} className={input}>
              {options.types.map((t) => (
                <option key={t} value={t}>
                  {t}
                </option>
              ))}
            </select>
          ))}
          <fieldset>
            <legend className="text-sm font-medium">Used for</legend>
            {usable.length === 0 ? (
              <p className="text-xs text-muted mt-2">Nebula does not call {form.type} models, so there is no use to allow.</p>
            ) : (
              <div className="flex flex-wrap gap-4 mt-2 text-sm">
                {usable.map((u) => (
                  <label key={u} className="inline-flex items-center gap-2">
                    <input
                      type="checkbox"
                      checked={form.uses.includes(u)}
                      onChange={(e) => set("uses", e.target.checked ? [...form.uses, u] : form.uses.filter((x) => x !== u))}
                    />
                    {USE_LABEL[u] ?? u}
                  </label>
                ))}
              </div>
            )}
            {fields.uses && (
              <p role="alert" className="text-xs text-bad mt-1">
                Used for {fields.uses}.
              </p>
            )}
          </fieldset>
          {date("Released on", "released_on")}
          {date("Retires on", "retires_on", "Empty: not announced. The Catalog suggests recording it as a notice.")}
          {date("Review on", "review_on", "A passed date lists the model for review; it does not switch it off.")}
          {text("Approval reference", "reference", "Where the approval is recorded, for example a ticket or a meeting.")}
          <div className="md:col-span-2">
            {row(
              "Conditions",
              "conditions",
              (domId) => (
                <textarea
                  id={domId}
                  rows={2}
                  maxLength={1000}
                  value={form.conditions}
                  onChange={(e) => set("conditions", e.target.value)}
                  className={input}
                />
              ),
              "Shown with the entry. They are not enforced.",
            )}
          </div>
          <div className="md:col-span-2">
            {row("Note", "note", (domId) => (
              <textarea
                id={domId}
                rows={2}
                maxLength={500}
                value={form.note}
                onChange={(e) => set("note", e.target.value)}
                className={input}
              />
            ))}
          </div>
        </div>
        <ErrorNotice error={error} className="mt-4" />
        <div className="flex gap-2 mt-5">
          <button onClick={save} disabled={busy} className={btn.primary}>
            {busy && <Loader2 size={14} className="animate-spin" />}
            {id ? "Save changes" : "Propose model"}
          </button>
          <button onClick={onBack} disabled={busy} className={btn.secondary}>
            Cancel
          </button>
        </div>
      </Card>
    </>
  );
}

// ---------------------------------------------------------------------------------------- one entry and its history
function RegisterHistory({ id, onBack, onEdit }: { id: string; onBack: () => void; onEdit: (id: string) => void }) {
  const [detail, setDetail] = useState<RegisterDetail | null>(null);
  const [error, setError] = useState<unknown>(null);
  useEffect(() => {
    api.modelRegisterEntry(id).then(setDetail).catch(setError);
  }, [id]);
  const e = detail?.entry;
  return (
    <>
      <button onClick={onBack} className={btn.back}>
        <ArrowLeft size={15} /> Register
      </button>
      <ErrorNotice error={error} className="mt-3" />
      {e && detail && (
        <div className="space-y-3 mt-3">
          <Card className="p-4">
            <div className="flex flex-wrap items-center gap-3">
              <h2 className="font-medium">
                {e.provider} {e.model} {e.versions}
              </h2>
              <Badge tone={TONE[e.status]}>{statusLabel(e.status)}</Badge>
              {detail.can_edit && (
                <span className="ml-auto">
                  <IconButton
                    icon={Pencil}
                    label={`Edit ${e.model} ${e.versions}`.trim()}
                    tip="Edit"
                    onClick={() => onEdit(e.register_id)}
                  />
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
                  ["Note", e.note ?? "–"],
                ] as [string, string][]
              ).map(([k, v]) => (
                <div key={k}>
                  <dt className="text-xs text-muted">{k}</dt>
                  <dd>{v}</dd>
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
                    {["Decision", "When", "Used for", "Rationale", "Reference"].map((h) => (
                      <th key={h} className="px-3 py-2 text-left font-medium">
                        {h}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {detail.decisions.map((d) => (
                    <tr key={d.decision_id} className="border-t border-line align-top">
                      <td className="px-3 py-2">{d.decision}</td>
                      <td className="px-3 py-2 whitespace-nowrap">{fmt.when(d.decided_at)}</td>
                      <td className="px-3 py-2">{d.uses.map((u) => USE_LABEL[u] ?? u).join(", ") || "–"}</td>
                      <td className="px-3 py-2">{d.rationale ?? "–"}</td>
                      <td className="px-3 py-2">{d.reference ?? "–"}</td>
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
                  {["Saved", "By", "Status", "Versions", "Platforms", "Used for"].map((h) => (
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
                    <td className="px-3 py-2">{h.platforms.join(", ") || "any"}</td>
                    <td className="px-3 py-2">{h.uses.map((u) => USE_LABEL[u] ?? u).join(", ") || "none"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </Card>
        </div>
      )}
    </>
  );
}
