import { useEffect, useMemo, useState } from "react";
import { CheckCircle2, ExternalLink, Loader2, Play, RefreshCw, ShieldAlert, XCircle } from "lucide-react";
import { api, DevPrompt, fmt, Model, PlaygroundRunItem, PlaygroundRunRow, PublishedPrompt } from "../api";
import { isOpen, STATUS_LABEL, STATUS_TONE } from "../lib/activity";
import { RunningInBackground, useActivity, useJob } from "./Activity";
import Markdown from "./Markdown";
import Page, { Card } from "./Page";
import { ErrorNotice, Badge, btn, Empty, JsonView, OpenButton, Pagination, Tabs, usePageState } from "./ui";

type Mode = "case" | "text";
type Source = "published" | "development";
const GENERAL = "__general__";
type Choice = {
  key: string;
  name: string;
  short_name: string;
  version: string | null;
  label: string;
  variables: string[];
  status: string;
  commit_message: string | null;
  approved_by?: string;
};

// Run a prompt on one governed model, exactly as its evaluation would send it:
//  - General (no prompt): the user's text straight to the model
//  - Published: each prompt at its published version (@champion), what users get
//  - In development: registered versions not published yet (pending review / approved), for authors
// A run is a background job (Q7): the page follows it, the person may leave, and History reopens earlier runs
// (#playground/run/<job id>, also where a finish notice leads).
export const RUN_ROUTE = "run";

/** What the result card shows: the run with its first model's answer (the page asks one model at a time). */
function resultOf(item: PlaygroundRunItem) {
  const run = item.result;
  if (!run) return null;
  return { ...run, ...(run.results?.[0] ?? {}), general: run.mode === "text" };
}

export default function Playground({
  models,
  route,
  onRoute,
  onOpenRegistry,
  onOpenJob,
}: {
  models: Model[];
  route: string[];
  onRoute: (parts: string[]) => void;
  onOpenRegistry: (name?: string, version?: string) => void;
  onOpenJob: (id: string) => void;
}) {
  const [published, setPublished] = useState<PublishedPrompt[] | null>(null);
  const [development, setDevelopment] = useState<DevPrompt[]>([]);
  const [source, setSource] = useState<Source>(route[1] ? "development" : "published");
  const [choiceKey, setChoiceKey] = useState<string>(GENERAL);
  const [cases, setCases] = useState<{ case_id: string; label: string; inputs?: Record<string, any> }[]>([]);
  const [model, setModel] = useState("");
  const [mode, setMode] = useState<Mode>("case");
  const [caseId, setCaseId] = useState("");
  const [text, setText] = useState("");
  const [vars, setVars] = useState<Record<string, string>>({});
  const [result, setResult] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [view, setView] = useState<"output" | "raw" | "input">("output");
  const opened = route[0] === RUN_ROUTE ? (route[1] ?? null) : null;
  const [jobId, setJobId] = useState<string | null>(opened);
  const { job, error: jobError } = useJob(jobId);
  const [ended, setEnded] = useState<PlaygroundRunItem | null>(null);
  const [polling, setPolling] = useState(false);
  useEffect(() => {
    if (opened) setJobId(opened);
  }, [opened]);
  // the run ended (or was opened from History): read what the models answered
  useEffect(() => {
    if (!jobId || !job || job.job_id !== jobId || isOpen(job.status)) return;
    let live = true;
    api
      .playgroundRun(jobId)
      .then((item) => {
        if (!live) return;
        setEnded(item);
        setResult(resultOf(item));
        setView("output");
      })
      .catch((e) => live && setError(e));
    return () => {
      live = false;
    };
  }, [jobId, job?.status]); // eslint-disable-line react-hooks/exhaustive-deps -- read once per status change
  // without the job feed (activity switched off, or /api/jobs refused) the run itself says when it ended
  useEffect(() => {
    if (!jobId || !jobError) return;
    let live = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const check = () =>
      api
        .playgroundRun(jobId)
        .then((item) => {
          if (!live) return;
          if (isOpen(item.status)) {
            setPolling(true);
            timer = setTimeout(check, 1500);
            return;
          }
          setPolling(false);
          setEnded(item);
          setResult(resultOf(item));
          setView("output");
        })
        .catch((e) => {
          if (!live) return;
          setPolling(false);
          setError(e);
        });
    check();
    return () => {
      live = false;
      if (timer) clearTimeout(timer);
    };
  }, [jobId, jobError]);

  function loadPrompts() {
    setPublished(null);
    api
      .playgroundPrompts()
      .then((r) => {
        setPublished(r.prompts);
        setDevelopment(r.development);
      })
      .catch((e) => {
        setPublished([]);
        setError(e);
      });
  }
  useEffect(loadPrompts, []);
  useEffect(() => {
    if (!model && models.length) setModel((models.find((m) => m.default) ?? models[0]).key);
  }, [models, model]);

  const choices: Choice[] = useMemo(
    () =>
      source === "published"
        ? (published ?? []).map((p) => ({
            key: `${p.name}@champion`,
            name: p.name,
            short_name: p.short_name,
            version: null,
            label: `${p.short_name} · v${p.version} (published)`,
            variables: p.variables,
            status: "published",
            commit_message: p.commit_message,
            approved_by: p.approved_by,
          }))
        : development.map((d) => ({
            key: `${d.name}#${d.version}`,
            name: d.name,
            short_name: d.short_name,
            version: d.version,
            label: `${d.short_name} · v${d.version} (${d.status}${d.latest ? ", latest" : ""})`,
            variables: d.variables,
            status: d.status,
            commit_message: d.commit_message,
          })),
    [source, published, development],
  );

  // deep link from the Prompt Registry: #playground/<prompt>/<version>
  useEffect(() => {
    const [name, version] = route;
    if (!name || published == null) return;
    const decoded = decodeURIComponent(name);
    const isPublished = published.find((p) => p.name === decoded && (!version || p.version === version));
    if (isPublished && !development.find((d) => d.name === decoded && d.version === version)) {
      setSource("published");
      setChoiceKey(`${decoded}@champion`);
    } else if (version) {
      setSource("development");
      setChoiceKey(`${decoded}#${version}`);
    }
  }, [route.join("/"), published == null]);

  const general = choiceKey === GENERAL;
  const choice = choices.find((c) => c.key === choiceKey);
  useEffect(() => {
    if (!general && !choice && published != null) setChoiceKey(GENERAL);
  }, [source, choices.length]);
  const hasVars = (choice?.variables.length ?? 0) > 0;

  useEffect(() => {
    // cases follow the prompt's use case (claims files, or its golden set)
    if (general || !choice) return;
    setResult(null);
    api
      .cases(choice.name)
      .then((c) => {
        setCases(c);
        setCaseId(c[0]?.case_id ?? "");
      })
      .catch(() => setCases([]));
  }, [choice?.name]);
  useEffect(() => {
    // golden case fills the variables (editable afterwards)
    if (!hasVars || mode !== "case") return;
    const c = cases.find((x) => x.case_id === caseId);
    if (c?.inputs)
      setVars(
        Object.fromEntries(
          choice!.variables.map((v) => [v, typeof c.inputs![v] === "string" ? c.inputs![v] : JSON.stringify(c.inputs![v] ?? "")]),
        ),
      );
  }, [caseId, cases, hasVars, mode]);

  const selectedModel = models.find((m) => m.key === model);
  const pick = (key: string) => {
    setChoiceKey(key);
    setResult(null);
    const c = choices.find((x) => x.key === key);
    onRoute(c ? [encodeURIComponent(c.name), ...(c.version ? [c.version] : [])] : []);
  };

  async function run() {
    setBusy(true);
    setError(null);
    setResult(null);
    setEnded(null);
    try {
      // the run starts in the background (202) and the page follows it; no system prompt in General
      const started = general
        ? await api.playground([model], text)
        : choice
          ? await api.runPrompt({
              model,
              prompt_name: choice.name,
              version: choice.version,
              case_id: !hasVars && mode === "case" ? caseId : null,
              input: !hasVars && mode === "text" ? text : null,
              variables: hasVars ? vars : null,
            })
          : null;
      if (started) setJobId(started.job_id);
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  }

  const issues: string[] = result?.validation?.issues ?? [];
  const running = polling || (!!job && job.job_id === jobId && isOpen(job.status));
  const canRun =
    !busy &&
    !running &&
    !!model &&
    (general
      ? !!text.trim()
      : !!choice && (hasVars ? choice.variables.every((v) => (vars[v] ?? "").trim()) : mode === "case" ? !!caseId : !!text.trim()));
  return (
    <Page
      title="Playground"
      subtitle="Try a prompt on a model"
      info={
        <>
          <span className="block">
            <b>Published</b> prompts are what agents use. <b>In development</b> are versions nobody has approved yet.
          </span>
          <span className="block">Calls here are counted in Observability. Prices are illustrative.</span>
        </>
      }
    >
      <Card className="p-4">
        <div className="flex flex-wrap items-center gap-2 mb-3">
          <div className="flex rounded-lg border border-line overflow-hidden">
            {(["published", "development"] as Source[]).map((s) => (
              <button
                key={s}
                onClick={() => {
                  setSource(s);
                  setChoiceKey(GENERAL);
                  setResult(null);
                  onRoute([]);
                }}
                className={`px-3 py-1.5 text-sm ${source === s ? "bg-sunken font-medium" : "text-muted hover:bg-sunken"}`}
              >
                {s === "published" ? "Published" : `In development${development.length ? ` (${development.length})` : ""}`}
              </button>
            ))}
          </div>
          <button onClick={loadPrompts} className="ml-auto text-muted hover:text-ink" title="Reload prompts" aria-label="Reload prompts">
            <RefreshCw size={13} />
          </button>
        </div>
        <div className="grid md:grid-cols-2 gap-4">
          <label className="block">
            <div className="text-xs text-muted mb-1">Prompt</div>
            <select
              value={choiceKey}
              onChange={(e) => pick(e.target.value)}
              className="w-full rounded-lg border border-line bg-bg px-3 py-2 text-sm outline-none focus:border-accent/60"
            >
              <option value={GENERAL}>General (no prompt)</option>
              <optgroup
                label={
                  published == null
                    ? "Loading…"
                    : source === "published"
                      ? choices.length
                        ? "Published prompts"
                        : "No published prompts yet"
                      : choices.length
                        ? "In development (not reviewed)"
                        : "Nothing in development"
                }
              >
                {choices.map((c) => (
                  <option key={c.key} value={c.key}>
                    {c.label}
                  </option>
                ))}
              </optgroup>
            </select>
          </label>
          <label className="block">
            <div className="text-xs text-muted mb-1">Model</div>
            <select
              value={model}
              onChange={(e) => setModel(e.target.value)}
              className="w-full rounded-lg border border-line bg-bg px-3 py-2 text-sm outline-none focus:border-accent/60"
            >
              {models.map((m) => (
                <option key={m.key} value={m.key}>
                  {m.key} · {m.model_service.replace("system.ai.", "")}
                  {m.status !== "approved" ? ` (${m.status})` : ""}
                </option>
              ))}
            </select>
          </label>
        </div>
        <div className="mt-3 flex flex-wrap items-center gap-2 text-xs text-muted">
          {general ? (
            <>
              <span>Your text goes to the model as it is.</span>
            </>
          ) : (
            choice && (
              <>
                {choice.status === "published" ? <Badge tone="accent">published</Badge> : <Badge tone="warn">not approved yet</Badge>}
                {choice.approved_by && <span>approved by {choice.approved_by}</span>}
                {choice.commit_message && <span className="truncate max-w-xl">· {choice.commit_message}</span>}
                <button
                  onClick={() => onOpenRegistry(choice.name, choice.version ?? undefined)}
                  className="inline-flex items-center gap-1 text-accent underline underline-offset-2 hover:no-underline"
                >
                  Open in Prompt Registry <ExternalLink size={11} />
                </button>
              </>
            )
          )}
          {selectedModel && (
            <span>
              · {fmt.usd(selectedModel.input_usd_per_1m)} / {fmt.usd(selectedModel.output_usd_per_1m)} per 1M tokens
            </span>
          )}
        </div>
        {source === "development" && development.length === 0 && published != null && (
          <div className="mt-3 text-sm rounded-lg bg-sunken px-3 py-2 text-muted">
            Nothing in development. Create a prompt or a new version in the{" "}
            <button onClick={() => onOpenRegistry()} className="underline">
              Prompt Registry
            </button>
            , then test it here.
          </div>
        )}

        <div className="mt-4">
          {!general && (
            <div className="flex gap-2 mb-2">
              {(["case", "text"] as Mode[]).map((m) => (
                <button
                  key={m}
                  onClick={() => setMode(m)}
                  className={`text-sm rounded-lg border px-3 py-1.5 ${mode === m ? "border-accent bg-accent/10 text-accent" : "border-line hover:bg-sunken"}`}
                >
                  {m === "case" ? (hasVars ? "Golden case" : "Test case") : hasVars ? "Your own values" : "Free text"}
                </button>
              ))}
            </div>
          )}
          {!general && mode === "case" && (
            <select
              value={caseId}
              onChange={(e) => setCaseId(e.target.value)}
              className="w-full md:w-1/2 rounded-lg border border-line bg-bg px-3 py-2 text-sm outline-none focus:border-accent/60 mb-2"
            >
              {cases.map((c) => (
                <option key={c.case_id} value={c.case_id}>
                  {c.case_id}
                  {c.label ? ` · ${c.label}` : ""}
                </option>
              ))}
            </select>
          )}
          {!general && hasVars ? (
            <div className="space-y-2">
              {choice!.variables.map((v) => (
                <label key={v} className="block">
                  <div className="text-xs text-muted mb-1 font-mono">{`{{${v}}}`}</div>
                  <textarea
                    value={vars[v] ?? ""}
                    onChange={(e) => {
                      setVars({ ...vars, [v]: e.target.value });
                      if (mode === "case") setMode("text");
                    }}
                    rows={v.includes("narrative") || v.includes("message") ? 3 : 1}
                    className="w-full rounded-lg border border-line bg-bg px-3 py-2 text-sm outline-none focus:border-accent/60"
                  />
                </label>
              ))}
              <div className="text-xs text-muted">
                {cases.length
                  ? "Pick a golden case to fill the variables, then edit them freely."
                  : "No saved cases for this use case yet: fill in the values yourself."}
              </div>
            </div>
          ) : (
            (general || mode === "text") && (
              <textarea
                value={text}
                onChange={(e) => setText(e.target.value)}
                rows={4}
                placeholder={general ? "Ask anything…" : "User message sent after the prompt…"}
                className="w-full rounded-lg border border-line bg-bg px-3 py-2 text-sm outline-none focus:border-accent/60"
              />
            )
          )}
        </div>
        <button onClick={run} disabled={!canRun} className={`mt-4 ${btn.primary}`}>
          {busy || running ? <Loader2 size={14} className="animate-spin" /> : <Play size={14} />} Run
        </button>
        <ErrorNotice error={error} className="mt-3" compact />
      </Card>

      <div className="mt-6">
        <RunningInBackground job={job && job.job_id === jobId ? job : null} onOpen={() => jobId && onOpenJob(jobId)} />
      </div>
      {ended && !ended.result && (
        <Card className="p-4 text-sm">
          {ended.status === "succeeded"
            ? `This run's answers were cleared: runs are kept for ${ended.kept_days ?? 30} days.`
            : `This run ${STATUS_LABEL[ended.status].toLowerCase()}.`}{" "}
          <button onClick={() => onOpenJob(ended.job_id)} className={btn.link}>
            Open in Activity
          </button>
        </Card>
      )}

      {result && (
        <Card className="mt-6 p-4">
          <div className="flex flex-wrap items-center gap-2 mb-3">
            <div className="font-medium text-sm">{result.model}</div>
            {result.general ? (
              <Badge>General · no prompt</Badge>
            ) : (
              <Badge tone={result.published ? "accent" : "warn"}>
                {(result.prompt_name ?? "").split(".").pop()} v{result.prompt_version}
                {result.published ? " · published" : " · in development"}
              </Badge>
            )}
            {result.case_id && <Badge>{result.case_id}</Badge>}
            {result.status !== "ok" ? (
              <Badge tone="bad">{result.error}</Badge>
            ) : result.general ? null : result.validation?.json === false ? (
              <Badge tone="warn">
                <ShieldAlert size={12} /> not JSON
              </Badge>
            ) : issues.length ? (
              <Badge tone="bad">
                <XCircle size={12} /> {issues.length} gate issue{issues.length > 1 ? "s" : ""}: the evaluation would block this
              </Badge>
            ) : (
              <Badge tone="ok">
                <CheckCircle2 size={12} />{" "}
                {result.validation?.claim_contract
                  ? "contract valid · benefit_determination = Not determined"
                  : result.validation?.gates?.length
                    ? "all hard gates pass"
                    : "valid JSON"}
              </Badge>
            )}
          </div>
          {issues.length > 0 && (
            <ul className="mb-3 text-sm text-bad list-disc pl-5">
              {issues.map((i) => (
                <li key={i}>{i}</li>
              ))}
            </ul>
          )}
          {result.validation?.gates?.length > 0 && (
            <div className="flex flex-wrap gap-1.5 mb-3">
              {result.validation.gates.map((g: any) => (
                <Badge key={g.name} tone={g.passed ? "ok" : "bad"} title={g.detail}>
                  {g.passed ? "✓" : "✗"} {g.name}
                </Badge>
              ))}
            </div>
          )}
          {result.status === "ok" && (
            <>
              <Tabs
                value={view}
                onChange={setView}
                tabs={[
                  { id: "output", label: "Output" },
                  { id: "raw", label: "Raw response" },
                  { id: "input", label: "Input sent" },
                ]}
              />
              {view === "output" &&
                (result.output && !result.general ? <OutputText value={result.output} /> : <Markdown text={result.text} />)}
              {view === "raw" && <JsonView value={result.output ?? result.text} className="max-h-[28rem]" />}
              {view === "input" && <JsonView value={result.input} />}
            </>
          )}
          <div className="grid grid-cols-2 md:grid-cols-4 gap-2 mt-3 pt-3 border-t border-line text-xs">
            <div>
              <div className="text-muted">Latency</div>
              {fmt.ms(result.latency_ms)}
            </div>
            <div>
              <div className="text-muted">Tokens in / out</div>
              {fmt.int(result.input_tokens)} / {fmt.int(result.output_tokens)}
            </div>
            <div>
              <div className="text-muted">Cost (illustrative)</div>
              {fmt.usd(result.cost_usd)}
            </div>
            <div>
              <div className="text-muted">Served model</div>
              {result.served_model ?? "–"}
            </div>
          </div>
        </Card>
      )}
      <History
        current={jobId}
        version={`${jobId}|${job?.status ?? ""}`}
        onOpen={(id) => {
          setResult(null);
          setEnded(null);
          setJobId(id);
          onRoute([RUN_ROUTE, id]);
        }}
      />
    </Page>
  );
}

const th = "text-left font-medium px-3 py-2 whitespace-nowrap";

/** The person's own earlier runs, newest first, paged on the server; their answers open above. */
function History({ current, version, onOpen }: { current: string | null; version: string; onOpen: (id: string) => void }) {
  const paging = usePageState([]);
  const activity = useActivity();
  const [page, setPage] = useState<{ runs: PlaygroundRunRow[]; total: number } | null>(null);
  const [error, setError] = useState<unknown>(null);
  const load = () => {
    let live = true;
    api
      .playgroundHistory(paging.size, paging.offset)
      .then((p) => {
        if (!live) return;
        setPage(p);
        setError(null);
      })
      .catch((e) => live && setError(e));
    return () => {
      live = false;
    };
  };
  useEffect(load, [paging.size, paging.offset, version, activity.version]);
  return (
    <Card className="mt-6 overflow-hidden">
      <div className="px-4 py-3 border-b border-line font-medium text-sm">History</div>
      <ErrorNotice error={error} className="m-3" compact onRetry={load} />
      {page && page.runs.length === 0 ? (
        <div className="p-4">
          <Empty>No runs yet. Runs you start are kept here for 30 days.</Empty>
        </div>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="bg-sunken/60 text-muted">
              <tr>
                <th className={th}>Started</th>
                <th className={th}>Prompt</th>
                <th className={th}>Model</th>
                <th className={th}>Status</th>
                <th className={th}>Actions</th>
              </tr>
            </thead>
            <tbody>
              {(page?.runs ?? []).map((r) => {
                const s = r.summary;
                const what = s?.prompt_name ? `${s.prompt_name.split(".").pop()} v${s.prompt_version}` : "General";
                const failedModels = (s?.models ?? []).filter((m) => m.status !== "ok").length;
                return (
                  <tr key={r.job_id} className={`border-t border-line ${r.job_id === current ? "bg-selected" : ""}`}>
                    <td className="px-3 py-2 whitespace-nowrap">{fmt.when(r.queued_at)}</td>
                    <td className="px-3 py-2">
                      {what}
                      {s?.case_id ? <span className="text-muted"> · {s.case_id}</span> : null}
                    </td>
                    <td className="px-3 py-2">{(s?.models ?? []).map((m) => m.model).join(", ") || "–"}</td>
                    <td className="px-3 py-2">
                      <Badge tone={failedModels ? "bad" : STATUS_TONE[r.status]}>
                        {failedModels ? "Model error" : STATUS_LABEL[r.status]}
                      </Badge>
                    </td>
                    <td className="px-3 py-2">
                      <OpenButton name={`run of ${what}`} onClick={() => onOpen(r.job_id)} />
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      {page && page.total > 0 && (
        <Pagination
          className="px-3 py-2 border-t border-line"
          total={page.total}
          page={paging.page}
          size={paging.size}
          onPage={paging.setPage}
          onSize={paging.setSize}
        />
      )}
    </Card>
  );
}

// The model's JSON answer as readable text: field names become headings, lists become bullets.
const LABELS: Record<string, string> = {
  claim_id: "Claim ID",
  product_segment: "Product segment",
  summary: "Summary",
  key_facts: "Key facts",
  evidence_received: "Evidence received",
  evidence_to_confirm: "Evidence to confirm",
  inconsistencies: "Inconsistencies",
  recommended_examiner_actions: "Recommended examiner actions",
  risk_flags: "Risk flags",
  benefit_determination: "Benefit determination",
};
const label = (k: string) => LABELS[k] ?? k.replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase());
const scalar = (v: any) => (v == null || v === "" ? "–" : String(v));

function Value({ value }: { value: any }) {
  if (Array.isArray(value)) {
    if (!value.length) return <div className="text-muted">None</div>;
    return (
      <ul className="list-disc pl-5 space-y-1">
        {value.map((v, i) => (
          <li key={i}>{typeof v === "object" && v !== null ? <Value value={v} /> : scalar(v)}</li>
        ))}
      </ul>
    );
  }
  if (value && typeof value === "object") {
    return (
      <div className="space-y-1">
        {Object.entries(value).map(([k, v]) => (
          <div key={k}>
            <span className="text-muted">{label(k)}:</span>{" "}
            {typeof v === "object" && v !== null ? (
              <div className="pl-4">
                <Value value={v} />
              </div>
            ) : (
              scalar(v)
            )}
          </div>
        ))}
      </div>
    );
  }
  return <div className="whitespace-pre-wrap">{scalar(value)}</div>;
}

const isEmpty = (v: any) =>
  v == null ||
  v === "" ||
  (Array.isArray(v) && v.length === 0) ||
  (typeof v === "string" && ["n/a", "na", "none", "null", "-", "unknown", "not applicable"].includes(v.trim().toLowerCase()));
const LIST_FIELDS = [
  "key_facts",
  "evidence_received",
  "evidence_to_confirm",
  "inconsistencies",
  "recommended_examiner_actions",
  "risk_flags",
];

function OutputText({ value }: { value: Record<string, any> }) {
  const [showEmpty, setShowEmpty] = useState(false);
  // Out of scope: the model kept the JSON contract but there is no claim and nothing in any list,
  // so the summary is the whole answer (e.g. "the capital of India is unrelated to claim preparation").
  const outOfScope = "summary" in value && isEmpty(value.claim_id) && LIST_FIELDS.every((k) => isEmpty(value[k]));
  if (outOfScope) {
    return (
      <div className="rounded-lg border border-warn/40 bg-warn/5 px-4 py-3">
        <div className="text-xs font-medium text-warn mb-1">Out of scope · no claim content</div>
        <div className="text-[15px] leading-7 whitespace-pre-wrap">{scalar(value.summary)}</div>
        <div className="text-xs text-muted mt-2">
          The assistant declined; the full response (all contract fields, empty) is under Raw response.
        </div>
      </div>
    );
  }
  const header = ["claim_id", "product_segment", "benefit_determination"].filter((k) => k in value);
  const rest = Object.keys(value).filter((k) => !header.includes(k));
  const filled = rest.filter((k) => !isEmpty(value[k]));
  const empty = rest.filter((k) => isEmpty(value[k]));
  return (
    <div className="text-[15px] leading-7 max-h-[32rem] overflow-y-auto scrollbar-thin pr-1">
      {header.length > 0 && (
        <div className="flex flex-wrap gap-x-6 gap-y-1 text-sm mb-3 pb-3 border-b border-line">
          {header.map((k) => (
            <div key={k}>
              <span className="text-muted">{label(k)}:</span>{" "}
              <span
                className={
                  k === "benefit_determination"
                    ? value[k] === "Not determined"
                      ? "text-ok font-medium"
                      : "text-bad font-medium"
                    : "font-medium"
                }
              >
                {k === "product_segment" ? String(value[k]).replace(/_/g, " ") : scalar(value[k])}
              </span>
            </div>
          ))}
        </div>
      )}
      <div className="space-y-4">
        {(showEmpty ? rest : filled).map((k) => (
          <section key={k}>
            <h3 className="text-sm font-semibold mb-1">{label(k)}</h3>
            <Value value={value[k]} />
          </section>
        ))}
      </div>
      {empty.length > 0 && (
        <button onClick={() => setShowEmpty(!showEmpty)} className="mt-3 text-xs text-muted hover:text-ink">
          {showEmpty
            ? "Hide empty fields"
            : `Show ${empty.length} empty field${empty.length > 1 ? "s" : ""} (${empty.map(label).join(", ")})`}
        </button>
      )}
    </div>
  );
}
