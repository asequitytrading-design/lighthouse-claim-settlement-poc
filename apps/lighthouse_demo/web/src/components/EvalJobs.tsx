// Evaluation jobs started from the UI: a provider that polls while jobs run, the Run evaluation
// dialog, a progress card and finish notices. A job runs `lighthouse eval` for one registered
// version on the server (same path as the CLI).
import { createContext, ReactNode, useCallback, useContext, useEffect, useRef, useState } from "react";
import { CheckCircle2, ChevronDown, ChevronRight, Loader2, Play, Square, X, XCircle } from "lucide-react";
import { api, errorText, EvalJob, EvalOptions, fmt } from "../api";
import { jobsPollDelay, LOG_POLL_MS } from "../lib/poller";
import { usePolling } from "../lib/usePolling";
import { ErrorNotice, Badge, btn, CodeBlock, Modal, verdictTone } from "./ui";

type Nav = {
  openRun: (runId: string) => void;
  review: (promptName: string, version: string, runId: string) => void;
  configurations: (useCase: string) => void;
};
type Ctx = {
  jobs: EvalJob[];
  active: EvalJob[];
  refresh: () => void;
  start: (b: StartBody) => Promise<EvalJob>;
  cancel: (id: string) => Promise<void>;
  openDialog: (preset: DialogPreset) => void;
  /** Keep the job list current while the caller is shown (the Evaluations page); returns the release. */
  watch: () => () => void;
  nav: Nav;
};
type StartBody = {
  prompt_name: string;
  version: string;
  model?: string | null;
  judges: boolean;
  limit?: number | null;
  dataset?: string | null;
};
export type DialogPreset = {
  promptName?: string;
  version?: string;
  versions?: string[];
  note?: string;
  dataset?: string;
  chooseUseCase?: boolean;
};

const JobsContext = createContext<Ctx | null>(null);
export const useJobs = () => useContext(JobsContext)!;
const short = (n: string) => n.split(".").pop() ?? n;

/** `enabled` false (feature "evals" switched off): the job list is never asked for (PF4); its route answers "off". */
export function JobsProvider({ children, nav, enabled = true }: { children: ReactNode; nav: Nav; enabled?: boolean }) {
  const [jobs, setJobs] = useState<EvalJob[]>([]);
  const [dialog, setDialog] = useState<DialogPreset | null>(null);
  const [toasts, setToasts] = useState<EvalJob[]>([]);
  const [watching, setWatching] = useState(0);
  const seen = useRef<Record<string, boolean>>({});
  const first = useRef(true);

  // PF2: read once at start; after that only while a job runs (every 3 s) or the Evaluations page is open
  // (every 20 s); never in a hidden tab, never two at once, with backoff and a notice when it keeps failing.
  const enabledRef = useRef(enabled);
  enabledRef.current = enabled;
  const load = useCallback(
    () =>
      !enabledRef.current
        ? Promise.resolve()
        : api.evalJobs().then((list) => {
            if (!first.current) {
              // notify when a job we saw running is now done
              const finished = list.filter((j) => j.done && seen.current[j.job_id] === false);
              if (finished.length) setToasts((t) => [...finished, ...t].slice(0, 3));
            }
            first.current = false;
            list.forEach((j) => {
              seen.current[j.job_id] = j.done;
            });
            setJobs(list);
          }),
    [],
  );
  const active = jobs.filter((j) => !j.done);
  const polling = usePolling(load, () => jobsPollDelay({ active: active.length, watching }), { immediate: true });
  const { now: refresh, update } = polling;
  useEffect(() => {
    update();
  }, [active.length, watching, update]);
  const watch = useCallback(() => {
    setWatching((n) => n + 1);
    refresh(); // the page opens with a current list
    return () => setWatching((n) => n - 1);
  }, [refresh]);

  const start = async (b: StartBody) => {
    const job = await api.startEval(b);
    seen.current[job.job_id] = false;
    refresh();
    return job;
  };
  const cancel = async (id: string) => {
    await api.cancelEval(id);
    refresh();
  };

  return (
    <JobsContext.Provider value={{ jobs, active, refresh, start, cancel, openDialog: setDialog, watch, nav }}>
      {children}
      {dialog && <RunEvalDialog preset={dialog} onClose={() => setDialog(null)} />}
      <div className="fixed bottom-4 right-4 z-30 space-y-2 w-[22rem]">
        {polling.error != null && active.length + watching > 0 && (
          <ErrorNotice error={polling.error} compact onRetry={refresh} className="bg-panel shadow-lg" />
        )}
        {toasts.map((j) => (
          <FinishedToast key={j.job_id} job={j} onClose={() => setToasts((t) => t.filter((x) => x.job_id !== j.job_id))} />
        ))}
      </div>
    </JobsContext.Provider>
  );
}

/** The Evaluations page calls this: the job list stays current while it is shown (PF2). */
export function useWatchJobs() {
  const { watch } = useJobs();
  useEffect(() => watch(), [watch]);
}

export function cliEvalCommand(o: {
  profile?: string;
  promptName: string;
  configured?: string;
  version: string;
  model?: string | null;
  judges: boolean;
  limit?: number | null;
  dataset?: string | null;
}) {
  const parts = [`lighthouse --profile ${o.profile ?? "databricks"} eval --prompt ${o.version}`];
  if (o.configured && o.promptName !== o.configured) parts.push(`--prompt-name ${o.promptName}`);
  if (o.model) parts.push(`--model ${o.model}`);
  if (!o.judges) parts.push("--no-judges");
  if (o.limit) parts.push(`--limit ${o.limit}`);
  if (o.dataset) parts.push(`--dataset mlflow:${o.dataset}`);
  return parts.join(" ");
}

function RunEvalDialog({ preset, onClose }: { preset: DialogPreset; onClose: () => void }) {
  const { start, nav } = useJobs();
  const [options, setOptions] = useState<EvalOptions | null>(null);
  // use case -> prompt -> version -> dataset; chosen here when opened without a prompt (Evaluations page)
  const [useCases, setUseCases] = useState<{ name: string; use_case: string; prompt_name: string }[]>([]);
  const [promptName, setPromptName] = useState(preset.promptName ?? "");
  const [versions, setVersions] = useState<string[]>(preset.versions ?? (preset.version ? [preset.version] : []));
  const [version, setVersion] = useState(preset.version ?? "");
  useEffect(() => {
    if (!preset.chooseUseCase) return;
    api
      .useCases()
      .then((u) => {
        const withPrompt = u
          .filter((x) => !x.error && x.prompt.registered && x.can_evaluate !== false)
          .map((x) => ({ name: x.name, use_case: x.use_case ?? x.name, prompt_name: x.prompt_name }))
          .sort((a, b) => `${a.use_case} ${a.name}`.localeCompare(`${b.use_case} ${b.name}`));
        setUseCases(withPrompt);
        if (!promptName && withPrompt.length) setPromptName(withPrompt[0].prompt_name);
      })
      .catch((e) => setError(e));
  }, []);
  useEffect(() => {
    // versions of the chosen prompt, newest first; default the latest
    if (!promptName || (!preset.chooseUseCase && preset.versions)) return;
    api
      .promptVersions(promptName)
      .then((r) => {
        const vs = r.versions.map((v) => v.version);
        setVersions(vs);
        setVersion((cur) => (cur && vs.includes(cur) ? cur : (vs[0] ?? "")));
      })
      .catch((e) => setError(e));
  }, [promptName]);
  const [model, setModel] = useState("");
  const [judges, setJudges] = useState(true);
  const [limit, setLimit] = useState<string>("");
  const [dataset, setDataset] = useState<string>(preset.dataset ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  useEffect(() => {
    if (!promptName) return;
    setOptions(null);
    setDataset(preset.promptName === promptName ? (preset.dataset ?? "") : "");
    api
      .evalOptions(promptName)
      .then((o) => {
        setOptions(o);
        setModel((m) => m || o.default_model);
      })
      .catch((e) => setError(e));
  }, [promptName]);
  const spec = options?.spec;
  const [check, setCheck] = useState<null | {
    ok: boolean;
    errors: string[];
    warnings: string[];
    prompt_variables: string[];
    cases: number;
    loading?: boolean;
  }>(null);
  useEffect(() => {
    // does the chosen dataset fit this prompt version? (the server checks again on Start)
    if (!options?.spec.available) return;
    setCheck({ ok: false, errors: [], warnings: [], prompt_variables: [], cases: 0, loading: true });
    if (!version) return;
    api
      .evalCheck(promptName, version, dataset || null)
      .then(setCheck)
      .catch((e) => setCheck({ ok: false, errors: [errorText(e)], warnings: [], prompt_variables: [], cases: 0 }));
  }, [promptName, version, dataset, options?.spec.available]);
  const n = limit ? Math.min(Number(limit), spec?.cases ?? Number(limit)) : spec?.cases;
  const modelInfo = options?.models.find((m) => m.key === model);

  async function submit() {
    setBusy(true);
    setError(null);
    try {
      await start({ prompt_name: promptName, version, model, judges, limit: limit ? Number(limit) : null, dataset: dataset || null });
      onClose();
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  }

  if (spec?.configurations)
    return (
      <Modal
        title="Run evaluation"
        subtitle={short(promptName)}
        onClose={onClose}
        footer={
          <>
            <button onClick={onClose} className={btn.secondary}>
              Cancel
            </button>
            <button
              onClick={() => {
                onClose();
                nav.configurations(spec.configurations!);
              }}
              className={btn.primary}
            >
              Open configurations
            </button>
          </>
        }
      >
        {preset.note && <div className="text-sm rounded-lg bg-ok/10 text-ok px-3 py-2 mb-3">{preset.note}</div>}
        <div className="text-sm">
          This use case is evaluated with a saved configuration: it fixes the golden dataset version, the approved prompt scorers, the
          prompt versions and the models. Open its configurations to run one or create the first.
        </div>
      </Modal>
    );
  return (
    <Modal
      title="Run evaluation"
      subtitle={`${promptName ? short(promptName) : "Choose a use case"}: the result is the evidence for its review`}
      onClose={onClose}
      footer={
        <>
          <button onClick={onClose} className={btn.secondary}>
            Cancel
          </button>
          <button onClick={submit} disabled={busy || !spec?.available || !model || !version || !check?.ok} className={btn.primary}>
            {busy ? <Loader2 size={14} className="animate-spin" /> : <Play size={14} />} Start evaluation
          </button>
        </>
      }
    >
      {preset.chooseUseCase && (
        <label className="block mb-4">
          <div className="text-xs text-muted mb-1">Use case and prompt</div>
          <select
            value={promptName}
            onChange={(e) => {
              setPromptName(e.target.value);
              setVersion("");
            }}
            className="w-full rounded-lg border border-line bg-bg px-3 py-2 text-sm"
          >
            {useCases.length === 0 && <option value="">Loading prompts…</option>}
            {useCases.map((u) => (
              <option key={u.prompt_name} value={u.prompt_name}>
                {u.use_case === u.name ? u.name : `${u.use_case} · ${u.name}`}
              </option>
            ))}
          </select>
        </label>
      )}
      {!options && !error && (
        <div className="text-sm text-muted">
          <Loader2 size={14} className="inline animate-spin mr-2" />
          Loading options…
        </div>
      )}
      <ErrorNotice error={error} className="mb-3" />
      {options && (
        <div className="space-y-4">
          {preset.note && <div className="text-sm rounded-lg bg-ok/10 text-ok px-3 py-2">{preset.note}</div>}
          {!spec?.available && (
            <div className="text-sm rounded-lg bg-bad/10 text-bad px-3 py-2">This prompt has no evaluation spec: {spec?.reason}</div>
          )}
          <div className="grid md:grid-cols-2 gap-3">
            <label className="block">
              <div className="text-xs text-muted mb-1">Prompt version</div>
              <select
                value={version}
                onChange={(e) => setVersion(e.target.value)}
                className="w-full rounded-lg border border-line bg-bg px-3 py-2 text-sm"
              >
                {versions.map((v, i) => (
                  <option key={v} value={v}>
                    version {v}
                    {i === 0 ? " (latest)" : ""}
                  </option>
                ))}
              </select>
            </label>
            <label className="block">
              <div className="text-xs text-muted mb-1">Model under test</div>
              <select
                value={model}
                onChange={(e) => setModel(e.target.value)}
                className="w-full rounded-lg border border-line bg-bg px-3 py-2 text-sm"
              >
                {options.models.map((m) => (
                  <option key={m.key} value={m.key}>
                    {m.key}
                    {m.key === options.default_model ? " (profile default)" : ""}
                    {m.status && m.status !== "approved" ? ` · ${m.status}` : ""}
                  </option>
                ))}
              </select>
            </label>
          </div>
          {model === "medium" && (
            <div className="text-xs text-warn -mt-2">
              medium is a reasoning model: expect several minutes per run (p95 &gt; 2 min per case).
            </div>
          )}
          {modelInfo && <div className="text-xs text-muted -mt-2">{modelInfo.model_service}</div>}
          <div>
            <div className="text-xs text-muted mb-1">Scoring</div>
            <div className="grid md:grid-cols-2 gap-2">
              {[
                {
                  v: true,
                  t: "Full evidence",
                  d: `Hard gates + rubric + LLM judges (${options.judge_model}). Use this for a run you will review.`,
                },
                { v: false, t: "Quick check", d: "Hard gates + rubric only, no judges. Fast feedback while iterating; combined = rubric." },
              ].map((o) => (
                <button
                  key={String(o.v)}
                  onClick={() => setJudges(o.v)}
                  className={`text-left rounded-lg border px-3 py-2 ${judges === o.v ? "border-accent bg-accent/5" : "border-line hover:bg-sunken"}`}
                >
                  <div className="text-sm font-medium">{o.t}</div>
                  <div className="text-xs text-muted">{o.d}</div>
                </button>
              ))}
            </div>
          </div>
          <label className="block">
            <div className="text-xs text-muted mb-1">Golden dataset</div>
            <select
              value={dataset}
              onChange={(e) => setDataset(e.target.value)}
              className="w-full rounded-lg border border-line bg-bg px-3 py-2 text-sm"
            >
              <option value="">
                {spec?.golden?.adopted
                  ? `Golden set (owned, ${spec.golden.version}, ${spec.golden.records ?? "?"} cases)`
                  : `Golden set seed file: ${spec?.dataset} · ${spec?.cases ?? "?"} cases (not adopted yet)`}
              </option>
              {options.datasets.map((d) => (
                <option key={d.name} value={d.name}>
                  {d.short_name} ({d.version ?? "no version"}, {d.records ?? "?"} cases)
                </option>
              ))}
            </select>
          </label>
          {dataset && (
            <div className="text-xs text-warn -mt-2">
              Not the golden set: the run records this dataset and its version, and reviewers see it. Approvals normally rest on the golden
              set.
            </div>
          )}
          {check &&
            (check.loading ? (
              <div className="text-xs text-muted -mt-1">
                <Loader2 size={12} className="inline animate-spin mr-1" />
                Checking the golden dataset against version {version}…
              </div>
            ) : (
              <div className="-mt-1 space-y-1">
                {check.ok && (
                  <div className="text-xs rounded-md bg-ok/10 text-ok px-2 py-1">
                    Golden dataset fits version {version}: all {check.cases} records provide{" "}
                    {check.prompt_variables.length
                      ? check.prompt_variables.map((v) => `{{${v}}}`).join(", ")
                      : "the inputs the use case needs"}
                    .
                  </div>
                )}
                {check.errors.map((e) => (
                  <div key={e} className="text-xs rounded-md bg-bad/10 text-bad px-2 py-1">
                    Cannot run: {e}
                  </div>
                ))}
                {check.warnings.map((w) => (
                  <div key={w} className="text-xs rounded-md bg-warn/10 text-warn px-2 py-1">
                    {w}
                  </div>
                ))}
              </div>
            ))}
          <div className="grid md:grid-cols-2 gap-3 items-end">
            <label className="block">
              <div className="text-xs text-muted mb-1">Cases (empty = the whole golden dataset)</div>
              <input
                type="number"
                min={1}
                max={spec?.cases ?? 1000}
                value={limit}
                onChange={(e) => setLimit(e.target.value)}
                placeholder={`all ${spec?.cases ?? ""}`}
                className="w-full rounded-lg border border-line bg-bg px-3 py-2 text-sm"
              />
            </label>
            <div className="text-xs text-muted">
              Pass threshold {fmt.pct(spec?.pass_threshold)} · the spec's gates, rubric and judges apply to any golden dataset
            </div>
          </div>
          {limit && (
            <div className="text-xs text-warn -mt-2">
              A partial run ({n} cases) is fine for a quick look; base an approval on the whole golden set.
            </div>
          )}
          <details className="text-xs text-muted">
            <summary className="cursor-pointer">What is checked</summary>
            <div className="mt-2 space-y-1">
              <div>
                <span className="text-ink">Hard gates</span> (any failure blocks): {spec?.hard_gates?.join(", ")}
              </div>
              <div>
                <span className="text-ink">Rubric</span> (weighted): {spec?.rubric?.join(", ")}
              </div>
              {judges && (
                <div>
                  <span className="text-ink">LLM judges</span>: {spec?.judges?.join(", ")}
                </div>
              )}
            </div>
          </details>
          <CodeBlock
            label="Same run from the CLI"
            code={cliEvalCommand({
              profile: options.profile,
              promptName,
              configured: options.prompt_name,
              version,
              model,
              judges,
              limit: limit ? Number(limit) : null,
              dataset: dataset || null,
            })}
          />
          <div className="text-xs text-muted">
            You can keep working while it runs; a notice appears when it finishes.{" "}
            <button
              onClick={() => {
                onClose();
                nav.openRun("");
              }}
              className={btn.link}
            >
              All runs
            </button>
          </div>
        </div>
      )}
    </Modal>
  );
}

export function JobCard({ job, compact = false }: { job: EvalJob; compact?: boolean }) {
  const { cancel, nav } = useJobs();
  const [showLog, setShowLog] = useState(false);
  const [log, setLog] = useState<string[]>([]);
  // PF2: the open log is read at once, then every 2.5 s while the job runs, by the same rules as the job list
  const logPolling = usePolling(
    () => api.evalJob(job.job_id).then((j) => setLog(j.log ?? [])),
    () => (showLog && !job.done ? LOG_POLL_MS : null),
  );
  const { now: readLog, update: updateLog } = logPolling;
  useEffect(() => {
    if (showLog) readLog();
    else updateLog();
  }, [showLog, job.job_id, job.done, readLog, updateLog]);
  const pct = job.progress ? job.progress[0] / Math.max(1, job.progress[1]) : null;
  const icon = !job.done ? (
    <Loader2 size={15} className="animate-spin text-accent" />
  ) : job.status === "finished" ? (
    <CheckCircle2 size={15} className="text-ok" />
  ) : job.status === "blocked" ? (
    <XCircle size={15} className="text-bad" />
  ) : (
    <XCircle size={15} className="text-muted" />
  );

  return (
    <div className="rounded-lg border border-line bg-panel p-3">
      <div className="flex items-center gap-2 flex-wrap">
        {icon}
        <span className="text-sm font-medium">
          {short(job.prompt_name)} v{job.version}
        </span>
        <span className="text-xs text-muted">
          {job.config_name ? `${job.config_name} · ` : ""}
          {job.model} · {job.judges ? "full evidence" : "quick check"}
          {job.limit ? ` · ${job.limit} cases` : ""} · {job.dataset ? job.dataset.split(".").pop() : "golden set"}
        </span>
        <div className="flex-1" />
        {job.verdict && (
          <Badge tone={verdictTone(job.verdict)}>
            {job.verdict}
            {job.combined_score != null ? ` · ${fmt.pct(job.combined_score)}` : ""}
          </Badge>
        )}
        {(job.status === "failed" || job.status === "cancelled") && (
          <Badge tone={job.status === "failed" ? "bad" : "muted"}>{job.status}</Badge>
        )}
        <span className="text-xs text-muted">
          {job.elapsed_s != null
            ? `${Math.floor(job.elapsed_s / 60)}:${String(Math.round(job.elapsed_s % 60)).padStart(2, "0")}`
            : "queued"}
        </span>
      </div>
      {!job.done && (
        <div className="mt-2">
          <div className="text-xs text-muted mb-1">{job.phase}</div>
          <div className="h-1.5 rounded-full bg-sunken overflow-hidden">
            <div
              className={`h-full bg-accent ${pct == null ? "animate-pulse w-1/3" : ""}`}
              style={pct != null ? { width: `${Math.max(4, pct * 100)}%` } : undefined}
            />
          </div>
        </div>
      )}
      {job.error && <div className="text-xs text-bad mt-2 break-words">{job.error}</div>}
      <div className="flex items-center gap-3 mt-2 text-xs">
        {job.run_id && (
          <button onClick={() => nav.openRun(job.run_id!)} className={btn.link}>
            Open results
          </button>
        )}
        {job.run_id && job.status === "finished" && (
          <button onClick={() => nav.review(job.prompt_name, job.version, job.run_id!)} className={btn.link}>
            Review this run
          </button>
        )}
        {job.run_id && job.status === "blocked" && (
          <span className="text-muted">Blocked runs cannot be approved: open the results to see which gate failed.</span>
        )}
        {!job.done && (
          <button onClick={() => cancel(job.job_id)} className="text-muted hover:text-bad inline-flex items-center gap-1">
            <Square size={11} /> Cancel
          </button>
        )}
        {!compact && (
          <button onClick={() => setShowLog(!showLog)} className="text-muted hover:text-ink inline-flex items-center gap-1 ml-auto">
            {showLog ? <ChevronDown size={12} /> : <ChevronRight size={12} />} Log
          </button>
        )}
      </div>
      {showLog && logPolling.error != null && <ErrorNotice error={logPolling.error} compact onRetry={readLog} className="mt-2" />}
      {showLog && (
        <pre className="mt-2 bg-sunken rounded-lg p-2 text-xs max-h-48 overflow-auto scrollbar-thin whitespace-pre-wrap">
          {log.length ? log.join("\n") : "No output yet."}
        </pre>
      )}
    </div>
  );
}

function FinishedToast({ job, onClose }: { job: EvalJob; onClose: () => void }) {
  const { nav } = useJobs();
  useEffect(() => {
    const t = setTimeout(onClose, 30000);
    return () => clearTimeout(t);
  }, []);
  const ok = job.status === "finished";
  return (
    <div
      role="status"
      className={`rounded-xl border shadow-lg bg-panel p-3 ${ok ? "border-ok/40" : job.status === "blocked" ? "border-bad/40" : "border-line"}`}
    >
      <div className="flex items-start gap-2">
        {ok ? (
          <CheckCircle2 size={16} className="text-ok mt-0.5" />
        ) : (
          <XCircle size={16} className={job.status === "blocked" ? "text-bad mt-0.5" : "text-muted mt-0.5"} />
        )}
        <div className="flex-1 min-w-0">
          <div className="text-sm font-medium">
            Evaluation {job.status === "finished" ? "finished" : job.status}: {short(job.prompt_name)} v{job.version}
          </div>
          <div className="text-xs text-muted">
            {job.verdict
              ? `${job.verdict}${job.combined_score != null ? ` · combined ${fmt.pct(job.combined_score)}` : ""}`
              : (job.error ?? job.phase)}
          </div>
          <div className="flex gap-3 mt-1.5 text-xs">
            {job.run_id && (
              <button
                onClick={() => {
                  nav.openRun(job.run_id!);
                  onClose();
                }}
                className={btn.link}
              >
                Open results
              </button>
            )}
            {ok && job.run_id && (
              <button
                onClick={() => {
                  nav.review(job.prompt_name, job.version, job.run_id!);
                  onClose();
                }}
                className={btn.link}
              >
                Review this run
              </button>
            )}
          </div>
        </div>
        <button onClick={onClose} className="text-muted hover:text-ink">
          <X size={14} />
        </button>
      </div>
    </div>
  );
}
