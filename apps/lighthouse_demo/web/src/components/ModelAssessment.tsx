// Model Management, Assessment (MM10): measure a model before the council decides, on screening cases and golden sets, and
// show the result as a scorecard (value, limit, met / not met / missing for each parameter and model). The page gives the
// council facts; it never approves a model. Facts a measure cannot find (region, data use, contract) are entered by a person
// with their source.
import { useEffect, useState } from "react";
import { ArrowLeft, ClipboardCheck, ListPlus, Loader2, Pencil, Play, Plus, Square } from "lucide-react";
import {
  api,
  ApiError,
  Assessment,
  jobs,
  AssessmentDetail,
  AssessmentEstimate,
  AssessmentList,
  ModelInfo,
  Parameter,
  ParameterList,
  PromptSummary,
  ScoreRow,
} from "../api";
import { ACTIVE_POLL_MS } from "../lib/poller";
import { usePolling } from "../lib/usePolling";
import { announce } from "./a11y";
import { ConfirmDialog } from "./Confirm";
import { Card } from "./Page";
import { Badge, btn, Empty, ErrorNotice, IconButton, Modal, Pagination, Stat, usePageState } from "./ui";

const input = "mt-1 w-full rounded-lg border border-line bg-bg px-3 py-1.5 text-sm";
const STATE_TONE: Record<string, string> = { met: "ok", not_met: "bad", missing: "warn", information: "muted" };
const STATE_TEXT: Record<string, string> = { met: "Met", not_met: "Not met", missing: "Missing", information: "For information" };
const STATUS_TONE: Record<string, string> = { completed: "ok", running: "accent", queued: "accent", failed: "bad", cancelled: "muted" };
const VERDICT: Record<string, { tone: string; text: string }> = {
  meets: { tone: "ok", text: "Meets every required limit" },
  does_not_meet: { tone: "bad", text: "Misses a required limit" },
  incomplete: { tone: "warn", text: "Incomplete: something required is missing" },
};
const GROUP: Record<string, string> = {
  quality: "Quality",
  behaviour: "Behaviour",
  reliability: "Reliability",
  safety: "Safety",
  performance: "Speed and cost",
  fact: "Facts a person enters",
};
const OPEN = ["queued", "running"];

const shown = (v: string | null, unit: string) =>
  v == null || v === "" ? "–" : `${v}${unit === "%" ? " %" : unit && unit !== "score 0-1" ? ` ${unit}` : ""}`;
const limitText = (r: ScoreRow) =>
  r.kind === "fact"
    ? "entered"
    : r.limit == null || r.requirement === "information"
      ? "–"
      : `${r.direction === "at_least" ? "at least" : "at most"} ${shown(r.limit, r.unit)}`;

// ------------------------------------------------------------------------------------------ one entry's assessments
export function AssessEntry({ id, onRoute }: { id: string; onRoute: (parts: string[]) => void }) {
  const [list, setList] = useState<AssessmentList | null>(null);
  const [label, setLabel] = useState("");
  const [error, setError] = useState<unknown>(null);
  const [starting, setStarting] = useState(false);
  const [canStart, setCanStart] = useState(false);
  const [again, setAgain] = useState(0);
  const { page, size, setPage, setSize, offset } = usePageState([id]);
  useEffect(() => {
    api
      .modelRegisterEntry(id)
      .then((d) => {
        setLabel(`${d.entry.model} ${d.entry.versions}`.trim());
        setCanStart(d.can_edit);
      })
      .catch(setError);
  }, [id]);
  const read = () => api.modelAssessments(id, size, offset).then((l) => (setList(l), setError(null)));
  const watching = !!list?.assessments.some((a) => OPEN.includes(a.status));
  const { update } = usePolling(read, () => (watching ? ACTIVE_POLL_MS : null));
  useEffect(() => {
    read().catch(setError);
  }, [id, size, offset, again]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => update(), [watching, update]);
  return (
    <>
      <button onClick={() => onRoute(["register"])} className={btn.back}>
        <ArrowLeft size={15} /> Register
      </button>
      <div className="flex items-center gap-3 mt-3 mb-3">
        <h2 className="text-base font-semibold">Assessments of {label || "this entry"}</h2>
        {canStart && (
          <button onClick={() => setStarting(true)} className={`${btn.primary} ml-auto`}>
            <Play size={14} /> Assess model
          </button>
        )}
      </div>
      <ErrorNotice error={error} />
      {list == null && error == null && <Card className="p-4 text-sm text-muted">Loading…</Card>}
      {list && (
        <Card className="overflow-hidden">
          {list.assessments.length === 0 ? (
            <Empty>No assessment yet.</Empty>
          ) : (
            <div className="overflow-x-auto scrollbar-thin">
              <table className="w-full text-sm">
                <thead className="text-xs text-muted">
                  <tr>
                    {["Model", "Compared with", "Started", "Calls", "Status"].map((h) => (
                      <th key={h} className="px-3 py-2 text-left font-medium">
                        {h}
                      </th>
                    ))}
                    <th className="px-3 py-2 text-left font-medium">Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {list.assessments.map((a) => (
                    <tr key={a.assessment_id} className="border-t border-line">
                      <td className="px-3 py-2 font-medium">{a.model_key}</td>
                      <td className="px-3 py-2">{a.compare_key ?? <span className="text-muted">–</span>}</td>
                      <td className="px-3 py-2 whitespace-nowrap">{a.created_at ? a.created_at.slice(0, 16).replace("T", " ") : "–"}</td>
                      <td className="px-3 py-2">{a.calls_planned ?? "–"}</td>
                      <td className="px-3 py-2">
                        <Badge tone={STATUS_TONE[a.status]}>{a.status}</Badge>
                      </td>
                      <td className="px-3 py-2">
                        <IconButton
                          icon={ClipboardCheck}
                          label={`Open the scorecard of ${a.model_key}`}
                          tip="Scorecard"
                          onClick={() => onRoute(["register", "assessment", a.assessment_id])}
                        />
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
      {starting && (
        <StartDialog
          registerId={id}
          onClose={() => setStarting(false)}
          onStarted={(assessmentId) => {
            setStarting(false);
            setAgain((n) => n + 1);
            announce("Assessment started");
            onRoute(["register", "assessment", assessmentId]);
          }}
        />
      )}
    </>
  );
}

// ------------------------------------------------------------------------------------------ the dialog before it starts
function StartDialog({ registerId, onClose, onStarted }: { registerId: string; onClose: () => void; onStarted: (id: string) => void }) {
  const [models, setModels] = useState<ModelInfo[] | null>(null);
  const [prompts, setPrompts] = useState<PromptSummary[]>([]);
  const [model, setModel] = useState("");
  const [compare, setCompare] = useState("");
  const [judge, setJudge] = useState("");
  const [sets, setSets] = useState<Record<string, string>>({});
  const [estimate, setEstimate] = useState<AssessmentEstimate | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    api
      .platformModels()
      .then((l) => {
        setModels(l.models);
        setModel(l.models.find((m) => m.register_id === registerId)?.key ?? "");
      })
      .catch(setError);
    api
      .prompts()
      .then(setPrompts)
      .catch(() => setPrompts([]));
  }, [registerId]);
  const assessed = (models ?? []).filter((m) => m.register_id === registerId);
  const task = assessed.find((m) => m.key === model)?.task;
  const others = (models ?? []).filter(
    (m) =>
      m.key !== model && m.task === task && m.roles.includes(task === "embeddings" ? "embedding" : "app") && m.allowed?.state === "allowed",
  ); // only a model the register allows: nothing else is a fair comparison
  const judges = (models ?? []).filter((m) => m.task === "chat" && m.key !== model && m.key !== compare && m.roles.includes("judge"));
  const body = () => ({
    register_id: registerId,
    model_key: model,
    compare_key: compare || null,
    judge: judge || null,
    datasets: Object.entries(sets).map(([prompt_name, version]) => ({ prompt_name, version })),
  });
  const chosen = Object.keys(sets).join("|");
  useEffect(() => {
    if (!model) return;
    let current = true;
    setEstimate(null);
    api
      .estimateAssessment(body())
      .then((e) => current && (setEstimate(e), setError(null)))
      .catch((e) => current && setError(e));
    return () => {
      current = false;
    };
  }, [model, compare, judge, chosen]); // eslint-disable-line react-hooks/exhaustive-deps
  const start = async () => {
    setBusy(true);
    try {
      onStarted((await api.startAssessment(body())).assessment_id);
    } catch (e) {
      setError(e);
      setBusy(false);
    }
  };
  const pick = (p: PromptSummary, on: boolean) =>
    setSets((s) => {
      const { [p.name]: _, ...rest } = s;
      return on ? { ...rest, [p.name]: p.published_version ?? p.latest_version ?? "" } : rest;
    });
  return (
    <Modal
      title="Assess model"
      subtitle="Calls the model, so it costs a little"
      onClose={onClose}
      wide
      footer={
        <>
          <button onClick={onClose} className={btn.secondary}>
            Cancel
          </button>
          <button onClick={start} disabled={busy || !model || !estimate} className={btn.primary}>
            {busy ? <Loader2 size={14} className="animate-spin" /> : <Play size={14} />} Start assessment
          </button>
        </>
      }
    >
      <ErrorNotice error={error} className="mb-3" />
      <div className="grid md:grid-cols-3 gap-3 text-sm">
        <label>
          Model to assess
          <select value={model} onChange={(e) => setModel(e.target.value)} className={input}>
            {assessed.length === 0 && <option value="">No catalog model names this entry</option>}
            {assessed.map((m) => (
              <option key={m.key} value={m.key}>
                {m.key}
              </option>
            ))}
          </select>
        </label>
        <label>
          Compare with an allowed model
          <select value={compare} onChange={(e) => setCompare(e.target.value)} className={input}>
            <option value="">No comparison</option>
            {others.map((m) => (
              <option key={m.key} value={m.key}>
                {m.key}
              </option>
            ))}
          </select>
        </label>
        <label>
          Judge for quality
          <select value={judge} onChange={(e) => setJudge(e.target.value)} className={input}>
            <option value="">No judge: quality stays missing</option>
            {judges.map((m) => (
              <option key={m.key} value={m.key}>
                {m.key}
                {m.family ? ` (${m.family})` : ""}
              </option>
            ))}
          </select>
        </label>
      </div>
      <fieldset className="mt-4 text-sm">
        <legend className="font-medium">Golden sets for quality (up to six prompts)</legend>
        <div className="mt-1 max-h-40 overflow-auto scrollbar-thin rounded-lg border border-line divide-y divide-line">
          {prompts.length === 0 && <div className="px-3 py-2 text-muted">No prompt to evaluate.</div>}
          {prompts.map((p) => (
            <label key={p.name} className="flex items-center gap-2 px-3 py-1.5">
              <input
                type="checkbox"
                checked={p.name in sets}
                disabled={!(p.name in sets) && Object.keys(sets).length >= 6}
                onChange={(e) => pick(p, e.target.checked)}
              />
              <span className="truncate">{p.short_name}</span>
              <span className="text-xs text-muted ml-auto">version {p.published_version ?? p.latest_version ?? "–"}</span>
            </label>
          ))}
        </div>
      </fieldset>
      <div role="status" className="mt-4 rounded-lg border border-line bg-sunken/60 px-3 py-2 text-sm">
        {estimate ? (
          <>
            <div>
              <strong>{estimate.screening_calls}</strong> screening calls
              {estimate.evaluations > 0 && (
                <>
                  {" "}
                  and <strong>{estimate.golden_calls}</strong> calls on the golden sets ({estimate.golden_set_cases}{" "}
                  {estimate.golden_set_cases === 1 ? "case" : "cases"}, run for each model), plus the judge's
                </>
              )}
              . Estimated cost:{" "}
              <strong>{estimate.estimated_cost == null ? "no price in force" : `$${estimate.estimated_cost.toFixed(4)}`}</strong>.
            </div>
            {estimate.quality_note && <div className="text-muted mt-1">{estimate.quality_note}</div>}
          </>
        ) : (
          <span className="text-muted">{model ? "Counting the calls…" : "Choose a model."}</span>
        )}
      </div>
    </Modal>
  );
}

// ------------------------------------------------------------------------------------------ the scorecard
export function Scorecard({ id, onRoute }: { id: string; onRoute: (parts: string[]) => void }) {
  const [detail, setDetail] = useState<AssessmentDetail | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [again, setAgain] = useState(0);
  const [stopping, setStopping] = useState(false);
  const [entering, setEntering] = useState<string | null>(null);
  const open = detail ? OPEN.includes(detail.assessment.status) : true;
  const read = () => api.modelAssessment(id).then((d) => (setDetail(d), setError(null)));
  const { update } = usePolling(read, () => (open ? ACTIVE_POLL_MS : null));
  useEffect(() => {
    read().catch(setError);
  }, [id, again]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => update(), [open, update]);
  const back = (
    <button onClick={() => onRoute(["register", "assess", detail?.assessment.register_id ?? ""])} className={btn.back}>
      <ArrowLeft size={15} /> Assessments
    </button>
  );
  if (!detail)
    return (
      <>
        {back}
        <ErrorNotice error={error} className="mt-3" />
        {!error && <Card className="p-4 mt-3 text-sm text-muted">Loading…</Card>}
      </>
    );
  const a: Assessment = detail.assessment;
  const groups = [...new Set(detail.rows.map((r) => r.group))];
  return (
    <>
      {back}
      <div className="flex flex-wrap items-center gap-3 mt-3 mb-3">
        <h2 className="text-base font-semibold">
          Scorecard of {a.model_key}
          {a.compare_key ? ` and ${a.compare_key}` : ""}
        </h2>
        <Badge tone={STATUS_TONE[a.status]}>{a.status}</Badge>
        {open && detail.can_start && (
          <button onClick={() => setStopping(true)} className={`${btn.secondary} ml-auto`}>
            <Square size={14} /> Stop assessment
          </button>
        )}
      </div>
      <ErrorNotice error={error} />
      <div className={`grid grid-cols-1 md:grid-cols-${Math.max(detail.models.length, 1) + 1} gap-3 mb-3`}>
        {detail.models.map((m) => (
          <Stat
            key={m}
            label={m}
            value={detail.verdicts[m] ? VERDICT[detail.verdicts[m]].text : "Running"}
            tone={(detail.verdicts[m] ? VERDICT[detail.verdicts[m]].tone : undefined) as "ok" | "warn" | "bad" | undefined}
            note="Facts for the council, not a decision"
          />
        ))}
        <Stat
          label="Job"
          value={detail.job ? detail.job.status : "–"}
          note={(open ? detail.job?.message : null) ?? (a.created_at ? a.created_at.slice(0, 16).replace("T", " ") : undefined)}
        />
      </div>
      {open && (
        <div role="status" className="mb-3 rounded-lg border border-line bg-sunken/60 px-3 py-2 text-sm flex items-center gap-2">
          <Loader2 size={14} className="animate-spin" aria-hidden />
          {detail.job?.message ?? "Waiting to start"}
          {detail.job?.progress != null && ` (${Math.round(detail.job.progress * 100)} %)`}
        </div>
      )}
      <Card className="overflow-hidden">
        {detail.rows.length === 0 ? (
          <Empty>{open ? "The scorecard fills in when the assessment finishes." : "This assessment wrote no results."}</Empty>
        ) : (
          <div className="overflow-x-auto scrollbar-thin">
            <table className="w-full text-sm">
              <thead className="text-xs text-muted">
                <tr>
                  <th className="px-3 py-2 text-left font-medium">Parameter</th>
                  <th className="px-3 py-2 text-left font-medium">Limit</th>
                  {detail.models.map((m) => (
                    <th key={m} className="px-3 py-2 text-left font-medium">
                      {m}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {groups.map((g) => (
                  <GroupRows key={g} group={g} rows={detail.rows.filter((r) => r.group === g)} models={detail.models} />
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
      {detail.can_start && detail.rows.some((r) => r.kind === "fact") && (
        <div className="mt-3 flex flex-wrap gap-2">
          {detail.models.map((m) => (
            <button key={m} onClick={() => setEntering(m)} className={btn.secondary}>
              <ListPlus size={14} /> Enter facts for {m}
            </button>
          ))}
        </div>
      )}
      {entering && (
        <FactsDialog
          id={id}
          model={entering}
          rows={detail.rows.filter((r) => r.kind === "fact")}
          onClose={() => setEntering(null)}
          onSaved={() => {
            setEntering(null);
            setAgain((n) => n + 1);
            announce("Facts saved");
          }}
        />
      )}
      {stopping && detail.job && (
        <ConfirmDialog
          title="Stop this assessment?"
          subtitle={a.model_key}
          action="Stop assessment"
          check={() => jobs.cancelImpact(detail.job!.job_id)}
          onConfirm={async () => {
            await api.cancelAssessment(id);
            setStopping(false);
            setAgain((n) => n + 1);
          }}
          onClose={() => setStopping(false)}
        >
          <p>
            The calls stop and the evaluations it started are cancelled. Nothing is written for a half-finished assessment, and the model
            can no longer be called by it.
          </p>
        </ConfirmDialog>
      )}
    </>
  );
}

function GroupRows({ group, rows, models }: { group: string; rows: ScoreRow[]; models: string[] }) {
  return (
    <>
      <tr className="border-t border-line bg-sunken/40">
        <th colSpan={2 + models.length} scope="colgroup" className="px-3 py-1.5 text-left text-xs font-medium text-muted">
          {GROUP[group] ?? group}
        </th>
      </tr>
      {rows.map((r) => (
        <tr key={r.key} className="border-t border-line align-top">
          <td className="px-3 py-2">
            <div className="font-medium">{r.name}</div>
            {r.requirement === "information" && <div className="text-xs text-muted">For information</div>}
          </td>
          <td className="px-3 py-2 whitespace-nowrap">{limitText(r)}</td>
          {models.map((m) => {
            const c = r.cells[m];
            return (
              <td key={m} className="px-3 py-2">
                {c ? (
                  <>
                    <div className="flex items-center gap-2">
                      <span className="font-medium">{shown(c.value, r.unit)}</span>
                      <Badge tone={STATE_TONE[c.state]}>{STATE_TEXT[c.state]}</Badge>
                    </div>
                    <div className="text-xs text-muted">
                      {c.reason ?? (c.cases != null ? `${c.cases} cases` : c.source ? `Source: ${c.source}` : "")}
                      {c.entered_by ? ` · entered by ${c.entered_by}` : ""}
                    </div>
                  </>
                ) : (
                  <span className="text-muted" title="This parameter does not apply to this kind of model">
                    –
                  </span>
                )}
              </td>
            );
          })}
        </tr>
      ))}
    </>
  );
}

function FactsDialog({
  id,
  model,
  rows,
  onClose,
  onSaved,
}: {
  id: string;
  model: string;
  rows: ScoreRow[];
  onClose: () => void;
  onSaved: () => void;
}) {
  const [values, setValues] = useState<Record<string, { value: string; source: string }>>(() =>
    Object.fromEntries(
      rows.map((r) => [
        r.key,
        { value: r.cells[model]?.entered_by ? (r.cells[model]?.value ?? "") : "", source: r.cells[model]?.source ?? "" },
      ]),
    ),
  );
  const [fields, setFields] = useState<Record<string, string>>({});
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const save = async () => {
    const facts = Object.fromEntries(Object.entries(values).filter(([, v]) => v.value.trim() || v.source.trim()));
    setBusy(true);
    try {
      await api.enterFacts(id, model, facts);
      onSaved();
    } catch (e) {
      setError(e);
      setFields(failure(e));
      setBusy(false);
    }
  };
  return (
    <Modal
      title={`Enter facts for ${model}`}
      subtitle="Each fact needs where it was found"
      onClose={onClose}
      wide
      footer={
        <>
          <button onClick={onClose} className={btn.secondary}>
            Cancel
          </button>
          <button onClick={save} disabled={busy} className={btn.primary}>
            Save facts
          </button>
        </>
      }
    >
      <ErrorNotice error={error} className="mb-3" />
      <div className="space-y-3 text-sm">
        {rows.map((r) => (
          <div key={r.key} className="grid md:grid-cols-2 gap-3">
            <label>
              {r.name}
              {r.requirement === "required" ? "" : " (optional)"}
              {r.choices.length ? (
                <select
                  value={values[r.key]?.value ?? ""}
                  onChange={(e) => setValues((v) => ({ ...v, [r.key]: { ...v[r.key], value: e.target.value } }))}
                  className={input}
                >
                  <option value="">Not entered</option>
                  {r.choices.map((c) => (
                    <option key={c} value={c}>
                      {c}
                    </option>
                  ))}
                </select>
              ) : (
                <input
                  value={values[r.key]?.value ?? ""}
                  maxLength={300}
                  onChange={(e) => setValues((v) => ({ ...v, [r.key]: { ...v[r.key], value: e.target.value } }))}
                  className={input}
                />
              )}
            </label>
            <label>
              Where it was found
              <input
                value={values[r.key]?.source ?? ""}
                maxLength={300}
                onChange={(e) => setValues((v) => ({ ...v, [r.key]: { ...v[r.key], source: e.target.value } }))}
                className={input}
              />
            </label>
            {fields[r.key] && (
              <p role="alert" className="md:col-span-2 text-xs text-bad">
                {fields[r.key]}
              </p>
            )}
          </div>
        ))}
      </div>
    </Modal>
  );
}

// ------------------------------------------------------------------------------------------ the parameters
export function ParametersTab() {
  const [list, setList] = useState<ParameterList | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [editing, setEditing] = useState<Parameter | null>(null);
  const [adding, setAdding] = useState(false);
  const [again, setAgain] = useState(0);
  useEffect(() => {
    api.modelParameters().then(setList).catch(setError);
  }, [again]);
  return (
    <>
      <ErrorNotice error={error} />
      {list == null && error == null && <Card className="p-4 text-sm text-muted">Loading the parameters…</Card>}
      {list && (
        <Card className="overflow-hidden">
          <div className="px-4 pt-3 pb-2 flex items-center text-sm">
            <span className="text-muted">A changed limit applies to new assessments; earlier ones keep the limit they used.</span>
            {list.can_edit && (
              <button onClick={() => setAdding(true)} className={`${btn.secondary} ml-auto`}>
                <Plus size={14} /> Add fact
              </button>
            )}
          </div>
          <div className="overflow-x-auto scrollbar-thin">
            <table className="w-full text-sm">
              <thead className="text-xs text-muted">
                <tr>
                  {["Parameter", "Group", "Limit", "Requirement", "Version"].map((h) => (
                    <th key={h} className="px-3 py-2 text-left font-medium">
                      {h}
                    </th>
                  ))}
                  {list.can_edit && <th className="px-3 py-2 text-left font-medium">Actions</th>}
                </tr>
              </thead>
              <tbody>
                {list.parameters.map((p) => (
                  <tr key={p.key} className="border-t border-line">
                    <td className="px-3 py-2">
                      <div className="font-medium">{p.name}</div>
                      <div className="text-xs text-muted">{p.description}</div>
                    </td>
                    <td className="px-3 py-2">{GROUP[p.group] ?? p.group}</td>
                    <td className="px-3 py-2 whitespace-nowrap">
                      {p.kind === "fact"
                        ? "entered"
                        : `${p.direction === "at_least" ? "at least" : "at most"} ${p.limit ?? 0}${p.unit === "%" ? " %" : ""}`}
                    </td>
                    <td className="px-3 py-2">
                      <Badge tone={p.requirement === "required" ? "accent" : "muted"}>
                        {p.requirement === "required" ? "Required" : "Information"}
                      </Badge>
                    </td>
                    <td className="px-3 py-2">{p.version}</td>
                    {list.can_edit && (
                      <td className="px-3 py-2">
                        <IconButton icon={Pencil} label={`Edit ${p.name}`} tip="Edit" onClick={() => setEditing(p)} />
                      </td>
                    )}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
      )}
      {editing && (
        <ParameterDialog
          parameter={editing}
          onClose={() => setEditing(null)}
          onSaved={() => {
            setEditing(null);
            setAgain((n) => n + 1);
            announce("Parameter saved as a new version");
          }}
        />
      )}
      {adding && (
        <FactDialog
          onClose={() => setAdding(false)}
          onSaved={() => {
            setAdding(false);
            setAgain((n) => n + 1);
            announce("Fact added");
          }}
        />
      )}
    </>
  );
}

function failure(e: unknown): Record<string, string> {
  if (!(e instanceof ApiError)) return {};
  try {
    return JSON.parse(e.detail).fields ?? {};
  } catch {
    return {};
  }
}

function ParameterDialog({ parameter, onClose, onSaved }: { parameter: Parameter; onClose: () => void; onSaved: () => void }) {
  const [limit, setLimit] = useState(String(parameter.limit ?? ""));
  const [requirement, setRequirement] = useState<string>(parameter.requirement);
  const [fields, setFields] = useState<Record<string, string>>({});
  const [error, setError] = useState<unknown>(null);
  const save = async () => {
    try {
      await api.changeParameter(parameter.key, parameter.kind === "fact" ? { requirement } : { limit, requirement });
      onSaved();
    } catch (e) {
      setError(e);
      setFields(failure(e));
    }
  };
  return (
    <Modal
      title={`Edit ${parameter.name}`}
      subtitle={`A new version ${parameter.version + 1} is saved; version ${parameter.version} stays`}
      onClose={onClose}
      footer={
        <>
          <button onClick={onClose} className={btn.secondary}>
            Cancel
          </button>
          <button onClick={save} className={btn.primary}>
            Save parameter
          </button>
        </>
      }
    >
      <ErrorNotice error={error} className="mb-3" />
      <div className="space-y-3 text-sm">
        {parameter.kind === "measure" && (
          <label className="block">
            Limit ({parameter.direction === "at_least" ? "at least" : "at most"}
            {parameter.unit ? `, ${parameter.unit}` : ""})
            <input value={limit} inputMode="decimal" onChange={(e) => setLimit(e.target.value)} className={input} />
            {fields.limit && <span className="text-xs text-bad">{fields.limit}</span>}
          </label>
        )}
        <label className="block">
          Requirement
          <select value={requirement} onChange={(e) => setRequirement(e.target.value)} className={input}>
            <option value="required">Required: the council needs it met</option>
            <option value="information">Information: shown, never decides</option>
          </select>
        </label>
      </div>
    </Modal>
  );
}

function FactDialog({ onClose, onSaved }: { onClose: () => void; onSaved: () => void }) {
  const [key, setKey] = useState("");
  const [name, setName] = useState("");
  const [choices, setChoices] = useState("");
  const [requirement, setRequirement] = useState("information");
  const [fields, setFields] = useState<Record<string, string>>({});
  const [error, setError] = useState<unknown>(null);
  const save = async () => {
    try {
      await api.addFactParameter({
        key,
        name,
        requirement,
        choices: choices
          .split(",")
          .map((c) => c.trim())
          .filter(Boolean),
      });
      onSaved();
    } catch (e) {
      setError(e);
      setFields(failure(e));
    }
  };
  return (
    <Modal
      title="Add fact"
      subtitle="A person enters it for each assessment, with its source"
      onClose={onClose}
      footer={
        <>
          <button onClick={onClose} className={btn.secondary}>
            Cancel
          </button>
          <button onClick={save} className={btn.primary}>
            Add fact
          </button>
        </>
      }
    >
      <ErrorNotice error={error} className="mb-3" />
      <div className="space-y-3 text-sm">
        <label className="block">
          Key (lower case, for example data_residency)
          <input value={key} onChange={(e) => setKey(e.target.value)} className={input} />
          {fields.key && <span className="text-xs text-bad">{fields.key}</span>}
        </label>
        <label className="block">
          Name
          <input value={name} onChange={(e) => setName(e.target.value)} className={input} />
          {fields.name && <span className="text-xs text-bad">{fields.name}</span>}
        </label>
        <label className="block">
          Allowed values, separated by commas (empty: free text)
          <input value={choices} onChange={(e) => setChoices(e.target.value)} className={input} />
        </label>
        <label className="block">
          Requirement
          <select value={requirement} onChange={(e) => setRequirement(e.target.value)} className={input}>
            <option value="required">Required</option>
            <option value="information">Information</option>
          </select>
        </label>
      </div>
    </Modal>
  );
}
