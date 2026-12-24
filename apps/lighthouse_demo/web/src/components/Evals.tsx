import { RowButton } from "./a11y";
import { head } from "./a11y";
import type React from "react";
import { useAccess } from "./Access";
import { Advice } from "./Guidance";
import { Fragment, ReactNode, useEffect, useMemo, useState } from "react";
import { ArrowLeft, Check, ChevronDown, ChevronRight, FlaskConical, GitCompare, Loader2, X } from "lucide-react";
import { api, CaseScores, CriterionRate, errorText, EvalRun, EvalRunDetail, fmt, RunTraces } from "../api";
import { ACTIVE_POLL_MS } from "../lib/poller";
import { usePolling } from "../lib/usePolling";
import Page, { Card } from "./Page";
import {
  Badge,
  Bar,
  btn,
  Empty,
  ErrorNotice,
  JsonView,
  KeyValues,
  MlflowLink,
  MultiSelect,
  OpenButton,
  Pagination,
  Tabs,
  usePageState,
  usePagination,
  Verdict,
  verdictTone,
} from "./ui";
import { JobCard, useJobs, useWatchJobs } from "./EvalJobs";
import { UseCaseRoute } from "./UseCasePage";
import { DatasetView, UseCasesView } from "./UseCases";

const short = (name?: string) => (name ?? "").split(".").pop() ?? "";
const ver = (v: unknown) => (/^\d+$/.test(String(v)) ? `v${v}` : String(v ?? "–"));

// MLflow-style evaluation runs: runs table -> run (overview, evaluation results, review) and compare.
export default function Evals({
  route,
  onRoute,
  onReview,
}: {
  route: string[];
  onRoute: (parts: string[]) => void;
  onReview: (promptName: string, version: string, runId: string) => void;
}) {
  const [first, second] = route;
  if (first === "compare" && second) return <Compare ids={second.split(",")} onBack={() => onRoute([])} onOpen={(id) => onRoute([id])} />;
  if (first) return <RunView runId={first} onBack={() => onRoute([])} onReview={onReview} />;
  return <RunsList onOpen={(id) => onRoute([id])} onCompare={(ids) => onRoute(["compare", ids.join(",")])} />;
}

// Use cases and Datasets are their own pages in the left panel (Track A); old #evals/usecases and
// #evals/datasets links are redirected by App.
export function UseCasesPage({
  route,
  onRoute,
  onOpenPrompt,
  onOpenDataset,
  onOpenRun,
}: {
  route: string[];
  onRoute: (parts: string[]) => void;
  onOpenPrompt: (name: string) => void;
  onOpenDataset: (spec: string) => void;
  onOpenRun: (id: string) => void;
}) {
  if (route[0])
    return <UseCaseRoute route={route} onRoute={onRoute} onOpenPrompt={onOpenPrompt} onOpenDataset={onOpenDataset} onOpenRun={onOpenRun} />;
  return (
    <Page
      title="Use cases"
      subtitle="What we build, and how each is tested"
      info={
        <>
          <span className="block">A use case holds its prompts, golden datasets and prompt scorers. In MLflow it is one experiment.</span>
          <span className="block">Use cases come from this platform's configuration or are created here.</span>
        </>
      }
    >
      <UseCasesView onRoute={onRoute} onOpenPrompt={onOpenPrompt} />
    </Page>
  );
}

export function DatasetsPage({ spec, onRoute }: { spec?: string; onRoute: (p: string[]) => void }) {
  const { openDialog } = useJobs();
  return (
    <Page
      title="Golden Datasets"
      subtitle="The cases evaluations run on"
      info={
        <>
          <span className="block">
            Each use case has one <b>main</b> golden dataset, its golden set, and can have <b>additional</b> ones. A <b>seed file</b> is the
            main one before you adopt it; adopt it once, then edit it here.
          </span>
          <span className="block">Every change makes a new version, and every run keeps the version it used.</span>
        </>
      }
    >
      <DatasetView
        selected={spec ? decodeURIComponent(spec) : undefined}
        onPick={(n) => onRoute(n ? [encodeURIComponent(n)] : [])}
        onRunEval={async (promptName, dataset) => {
          const { versions } = await api.promptVersions(promptName);
          openDialog({
            promptName,
            version: versions[0]?.version ?? "1",
            versions: versions.map((v) => v.version),
            dataset: dataset || undefined,
          });
        }}
      />
    </Page>
  );
}

function RunsList({ onOpen, onCompare }: { onOpen: (id: string) => void; onCompare: (ids: string[]) => void }) {
  const { can } = useAccess();
  const [runs, setRuns] = useState<EvalRun[] | null>(null);
  const [total, setTotal] = useState(0);
  const [facets, setFacets] = useState<Record<string, string[]>>({ prompt: [], version: [], model: [], verdict: [] });
  const [error, setError] = useState<unknown>(null);
  const [filters, setFilters] = useState<Record<string, string[]>>({ prompt: [], version: [], model: [], verdict: [] });
  const [picked, setPicked] = useState<string[]>([]);
  const { jobs, openDialog } = useJobs();
  useWatchJobs(); // PF2: jobs started elsewhere (CLI, another tab) show up while this list is open
  const doneCount = jobs.filter((j) => j.done).length;
  // Server-side paging (R14): filters go to the API and apply before paging; a filter change returns to page 1.
  const paging = usePageState([filters]);
  useEffect(() => {
    let live = true; // ignore a slower response for an older page or filter
    setRuns(null);
    api
      .evalRunsPage(paging.size, paging.offset, filters)
      .then((r) => {
        if (live) {
          setRuns(r.runs);
          setTotal(r.total);
          setFacets(r.facets);
          setError(null);
        }
      })
      .catch((e) => {
        if (live) {
          setRuns([]);
          setTotal(0);
          setError(e);
        }
      });
    return () => {
      live = false;
    };
  }, [doneCount, paging.page, paging.size, JSON.stringify(filters)]);
  const runEval = () => openDialog({ chooseUseCase: true }); // pick use case, version, dataset in the dialog
  const recentJobs = jobs.filter((j) => !j.done || Date.now() / 1000 - j.created_at < 3600).slice(0, 4);
  // versions travel as raw values ("4", "draft-…") and are shown as v4
  const versionLabels = useMemo(() => Object.fromEntries(facets.version.map((v) => [ver(v), v])), [facets.version]);
  const shown = runs ?? [];
  const toggle = (id: string) => setPicked((p) => (p.includes(id) ? p.filter((x) => x !== id) : [...p.slice(-3), id]));

  return (
    <Page
      title="Evaluations"
      subtitle="Test results of prompt versions"
      info={
        <>
          <span className="block">
            <b>Ready</b>: every gate passed and the score is high enough. A person still decides.
          </span>
          <span className="block">
            <b>Blocked</b>: at least one gate failed. <b>Needs work</b>: the score is too low.
          </span>
        </>
      }
    >
      <ErrorNotice error={error} className="mb-4" />
      <div className="flex flex-wrap items-center gap-2 mb-3">
        <MultiSelect
          label="Prompt"
          options={facets.prompt}
          value={filters.prompt}
          onChange={(v) => setFilters({ ...filters, prompt: v })}
        />
        <MultiSelect
          label="Version"
          options={Object.keys(versionLabels)}
          value={filters.version.map(ver)}
          onChange={(v) => setFilters({ ...filters, version: v.map((l) => versionLabels[l] ?? l) })}
        />
        <MultiSelect label="Model" options={facets.model} value={filters.model} onChange={(v) => setFilters({ ...filters, model: v })} />
        <MultiSelect
          label="Verdict"
          options={facets.verdict}
          value={filters.verdict}
          onChange={(v) => setFilters({ ...filters, verdict: v })}
        />
        <div className="flex-1" />
        {can("eval.run") && (
          <button onClick={runEval} className={btn.primary}>
            <FlaskConical size={14} /> Run evaluation
          </button>
        )}
        <button onClick={() => onCompare(picked)} disabled={picked.length < 2} className={btn.secondary}>
          <GitCompare size={14} /> Compare {picked.length >= 2 ? picked.length : ""} runs
        </button>
      </div>
      {recentJobs.length > 0 && (
        <div className="mb-3 space-y-2">
          <div className="text-xs text-muted">Started just now</div>
          {recentJobs.map((j) => (
            <JobCard key={j.job_id} job={j} />
          ))}
        </div>
      )}
      <Card className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead className="text-xs text-muted">
            <tr>
              {["", "Finished", "Prompt", "Version", "Model", "Cases", "Score", "Verdict", "Decision", "Actions"].map((h, i) => (
                <th key={i} className="text-left font-medium px-3 py-2 whitespace-nowrap">
                  {head(h, "Compare")}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {runs == null && (
              <tr>
                <td className="px-4 py-3 text-muted" colSpan={10}>
                  <Loader2 size={14} className="inline animate-spin mr-2" />
                  Loading…
                </td>
              </tr>
            )}
            {shown.map((r) => (
              <tr key={r.run_id} onClick={() => onOpen(r.run_id)} className="border-t border-line cursor-pointer hover:bg-sunken">
                <td className="px-3 py-2" onClick={(e) => e.stopPropagation()}>
                  <input
                    type="checkbox"
                    aria-label={`Compare the run of ${short(r.prompt_name)} ${ver(r.prompt_version)}, ${fmt.when(r.finished_at)}`}
                    checked={picked.includes(r.run_id)}
                    onChange={() => toggle(r.run_id)}
                  />
                </td>
                <td className="px-3 py-2 text-muted whitespace-nowrap">{fmt.when(r.finished_at)}</td>
                <td className="px-3 py-2">
                  <RowButton>{short(r.prompt_name)}</RowButton>
                </td>
                <td className="px-3 py-2">{ver(r.prompt_version)}</td>
                <td className="px-3 py-2 max-w-[14rem] truncate" title={`${r.model_key} · judge ${r.judge_model_key ?? "–"}`}>
                  {r.model_key}
                </td>
                <td title={`${r.dataset_name ?? "–"} ${r.dataset_version ?? ""}`} className="px-3 py-2">
                  {r.cases}
                </td>
                <td className="px-3 py-2 w-28">
                  <div>{fmt.pct(r.combined_score)}</div>
                  <Bar value={r.combined_score} tone={verdictTone(r.verdict)} />
                </td>
                <td className="px-3 py-2">
                  <Verdict value={r.verdict} />
                </td>
                <td className="px-3 py-2">
                  {r.review ? (
                    <Badge tone={r.review.decision === "approved" ? "ok" : "bad"} title={`${r.review.reviewer} · ${r.review.decided_at}`}>
                      {r.review.decision}
                    </Badge>
                  ) : (
                    <span className="text-xs text-muted">–</span>
                  )}
                </td>
                <td className="px-3 py-1.5">
                  <span className="inline-flex gap-1">
                    <OpenButton
                      name={`the run of ${short(r.prompt_name)} ${ver(r.prompt_version)}, ${fmt.when(r.finished_at)}`}
                      onClick={() => onOpen(r.run_id)}
                    />
                    <MlflowLink url={r.mlflow_url} name={`the run of ${short(r.prompt_name)} ${ver(r.prompt_version)}`} />
                  </span>
                </td>
              </tr>
            ))}
            {runs && shown.length === 0 && (
              <tr>
                <td colSpan={10}>
                  <Empty>No runs match the filters.</Empty>
                </td>
              </tr>
            )}
          </tbody>
        </table>
        <Pagination total={total} page={paging.page} size={paging.size} onPage={paging.setPage} onSize={paging.setSize} />
      </Card>
    </Page>
  );
}

function RunView({ runId, onBack, onReview }: { runId: string; onBack: () => void; onReview: (n: string, v: string, r: string) => void }) {
  const [data, setData] = useState<EvalRunDetail | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [tab, setTab] = useState<"overview" | "results" | "review">("results");
  useEffect(() => {
    setData(null);
    api
      .evalRun(runId)
      .then(setData)
      .catch((e) => setError(e));
  }, [runId]);
  const run = data?.run;
  const metrics = data?.mlflow?.metrics ?? {};

  return (
    <Page
      title={data?.mlflow?.run_name ?? `Run ${runId.slice(0, 8)}`}
      subtitle={run ? `${run.prompt_name} · version ${run.prompt_version} · ${run.model_key}` : runId}
      actions={
        <div className="flex items-center gap-3">
          <MlflowLink url={run?.mlflow_url} name="this run" />
          <button onClick={onBack} className={btn.back}>
            <ArrowLeft size={15} /> All runs
          </button>
        </div>
      }
    >
      <ErrorNotice error={error} className="mb-4" />
      {!data && !error && (
        <div className="text-sm text-muted">
          <Loader2 size={14} className="inline animate-spin mr-2" />
          Loading run…
        </div>
      )}
      {run && (
        <>
          <div className="grid grid-cols-2 md:grid-cols-6 gap-3 mb-4">
            <Card className="p-3 md:col-span-2">
              <div className="text-xs text-muted">Verdict</div>
              <div className="mt-1">
                <Badge tone={verdictTone(run.verdict)}>{run.verdict}</Badge>
              </div>
              <div className="text-xs text-muted mt-1">
                {run.review ? `${run.review.decision} by ${run.review.reviewer}` : "no review decision yet"}
              </div>
            </Card>
            {[
              ["Combined", run.combined_score],
              ["Hard gates", metrics["lighthouse/hard_gate_pass_rate"]],
              ["Rubric", metrics["lighthouse/rubric_score"]],
              ["Judges", metrics["lighthouse/judge_score"]],
            ].map(([l, v]) => (
              <Card key={String(l)} className="p-3">
                <div className="text-xs text-muted">{l}</div>
                <div className="text-xl font-semibold mt-0.5">{fmt.pct(v as number)}</div>
                <Bar value={v as number} />
              </Card>
            ))}
          </div>
          {(data.findings?.length as number) > 0 && (
            <div className="mb-4 space-y-2">
              <div className="text-sm font-medium">What to look at first</div>
              {data.findings!.slice(0, 3).map((f) => (
                <Advice key={f.text} level={f.level}>
                  {f.text}
                </Advice>
              ))}
            </div>
          )}
          <Tabs
            value={tab}
            onChange={setTab}
            tabs={[
              { id: "results", label: `Evaluation results (${run.cases ?? data.per_case.length})` },
              { id: "overview", label: "Overview" },
              { id: "review", label: "Review" },
            ]}
          />
          {tab === "results" && <Results runId={runId} perCase={data.per_case} criteria={data.criteria} />}
          {tab === "overview" && (
            <div className="grid md:grid-cols-2 gap-4">
              <Card className="p-4">
                <div className="text-sm font-medium mb-3">Pass rate per criterion</div>
                <div className="space-y-2">
                  {data.criteria.map((c) => (
                    <div key={`${c.kind}:${c.criterion}`} className="text-sm">
                      <div className="flex justify-between">
                        <span>
                          <Badge>{c.kind}</Badge> {c.criterion}
                        </span>
                        <span>{fmt.pct(c.pass_rate ?? c.mean_score)}</span>
                      </div>
                      <Bar value={c.pass_rate ?? c.mean_score} tone={(c.pass_rate ?? 1) >= 1 ? "ok" : c.kind === "gate" ? "bad" : "warn"} />
                    </div>
                  ))}
                  {data.criteria.length === 0 && <div className="text-sm text-muted">No per-criterion rows recorded.</div>}
                </div>
              </Card>
              <Card className="p-4 space-y-4">
                <div>
                  <div className="text-sm font-medium mb-2">Run</div>
                  <KeyValues
                    rows={[
                      ["Run ID", <span className="font-mono text-xs">{run.run_id}</span>],
                      ["Experiment", run.experiment_id],
                      [
                        "Golden dataset",
                        `${run.dataset_name ?? "–"} · ${run.dataset_version_label ? `${run.dataset_version_label} (${run.dataset_version})` : (run.dataset_version ?? "")}`,
                      ],
                      ["Eval spec", `${run.eval_spec ?? "–"} (${run.scorer_version ?? "–"})`],
                      [
                        "Prompt scorers chosen",
                        run.scorers
                          ? JSON.parse(run.scorers)
                              .map((s: { name: string; version?: string | number }) => (s.version ? `${s.name} v${s.version}` : s.name))
                              .join(", ")
                          : "all of the spec",
                      ],
                      ["Judge", run.judge_model_key],
                      ["Git commit", run.git_commit],
                      ["Started / finished", `${fmt.when(run.started_at)} → ${fmt.when(run.finished_at)}`],
                    ]}
                  />
                </div>
                {data.mlflow?.status === "ok" ? (
                  <>
                    <div>
                      <div className="text-sm font-medium mb-2">Parameters</div>
                      <JsonView value={data.mlflow.params} className="max-h-64" />
                    </div>
                    <div>
                      <div className="text-sm font-medium mb-2">Metrics</div>
                      <JsonView value={data.mlflow.metrics} className="max-h-48" />
                    </div>
                  </>
                ) : (
                  <div className="text-xs text-muted">MLflow details: {data.mlflow?.detail}</div>
                )}
              </Card>
            </div>
          )}
          {tab === "review" && (
            <Card className="p-4 text-sm space-y-3">
              {run.review ? (
                <div>
                  <span className="font-medium">{run.review.decision}</span> by {run.review.reviewer} on {fmt.when(run.review.decided_at)}{" "}
                  (version {run.review.prompt_version}).
                </div>
              ) : (
                <div className="text-muted">No review decision is recorded on this run yet.</div>
              )}
              <div className="text-muted">
                Approvals are recorded from the Prompt Registry: the decision is bound to this run's evidence and only an approval can
                publish the version.
              </div>
              {/^\d+$/.test(String(run.prompt_version)) ? (
                <button onClick={() => onReview(run.prompt_name, String(run.prompt_version), run.run_id)} className={btn.primary}>
                  Review version {run.prompt_version} with this run
                </button>
              ) : (
                <div className="space-y-2">
                  <div className="text-warn">
                    This run evaluated an unregistered draft ({run.prompt_version}): a template file, not a registry version, so it cannot
                    be approved. Drafts are for iterating without creating versions.
                  </div>
                  <div className="text-muted">
                    To release this text: register it (it becomes the next version), evaluate that version, then review it in the Prompt
                    Registry.
                  </div>
                  <pre className="bg-sunken rounded-lg p-3 text-xs overflow-x-auto">{`python scripts/register_prompt.py --profile databricks \\
    --template ${String(data?.mlflow?.params?.prompt_reference ?? "file:<draft path>").replace(/^file:/, "")} --change-note "<what changed>"
lighthouse --profile databricks eval --prompt <new version>`}</pre>
                  {data?.mlflow?.params?.prompt_reference && (
                    <div className="text-xs text-muted">
                      Draft source recorded on the run: <code>{data.mlflow.params.prompt_reference}</code>
                    </div>
                  )}
                </div>
              )}
            </Card>
          )}
        </>
      )}
    </Page>
  );
}

function Results({ runId, perCase, criteria }: { runId: string; perCase: CaseScores[]; criteria: CriterionRate[] }) {
  const [traces, setTraces] = useState<RunTraces | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  // Q6: the traces come from the run's eval.traces job; while it loads, asked again by PF2's rules (a few seconds,
  // backing off on failure), never longer than the page is shown
  const read = (reload = false) =>
    api
      .evalTraces(runId, reload)
      .then(setTraces)
      .catch((e) => setTraces({ status: "skipped", detail: errorText(e), traces: [] }));
  // Q6 review: a failed or partial load is loaded again only when the person asks (never on every poll)
  const loadAgain = () => {
    setTraces(null);
    read(true).then(() => update());
  };
  const loading = traces == null || traces.status === "loading";
  const { now, update } = usePolling(read, () => (loading ? ACTIVE_POLL_MS : null));
  useEffect(() => {
    setTraces(null);
    now();
  }, [runId]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => update(), [loading, update]);
  const byCase = useMemo(() => Object.fromEntries((traces?.traces ?? []).map((t) => [t.case_id, t])), [traces]);
  const cols = criteria.map((c) => `${c.kind}_${c.criterion}`);
  const rows = perCase.length
    ? perCase
    : (traces?.traces ?? []).map((t) => ({ case_id: t.case_id, scores: {}, failed: [] }) as unknown as CaseScores);
  const { visible, control } = usePagination(rows, [runId]);

  return (
    <Card className="overflow-x-auto">
      <div className="px-4 py-2 text-xs text-muted border-b border-line flex items-center gap-2">
        {loading ? (
          <>
            <Loader2 size={12} className="animate-spin" /> Loading the run's traces (request, response, judge rationales) in the background.
            The first load can take up to a minute; it shows here when it is ready.
          </>
        ) : traces.status === "ok" && traces.complete !== false ? (
          `${traces.traces.length} traces loaded from MLflow. Click a row for the request, response and every assessment with its rationale.`
        ) : (
          <>
            {traces.status === "ok"
              ? `${traces.traces.length} of ${traces.expected ?? "the"} traces loaded; the rest may still be on their way.`
              : `Traces: SKIPPED (${traces.detail}). Scores below come from Unity Catalog.`}
            {traces.can_reload && (
              <button onClick={loadAgain} className={btn.link}>
                Load again
              </button>
            )}
          </>
        )}
      </div>
      <table className="w-full text-sm">
        <thead className="text-xs text-muted">
          <tr>
            <th className="w-6" />
            <th className="text-left font-medium px-3 py-2">Case</th>
            <th className="text-left font-medium px-3 py-2">Combined</th>
            {cols.map((c) => (
              <th key={c} className="px-2 py-2 font-medium whitespace-nowrap text-left">
                {c.replace(/^(gate|rubric|judge)_/, "")}
                <div className="text-xs font-normal">{c.split("_")[0]}</div>
              </th>
            ))}
            <th className="text-left font-medium px-3 py-2">Response</th>
          </tr>
        </thead>
        <tbody>
          {visible.map((row) => {
            const t = byCase[row.case_id];
            const isOpen = open === row.case_id;
            return (
              <Fragment key={row.case_id}>
                <tr onClick={() => setOpen(isOpen ? null : row.case_id)} className="border-t border-line cursor-pointer hover:bg-sunken">
                  <td className="pl-3 text-muted">{isOpen ? <ChevronDown size={14} /> : <ChevronRight size={14} />}</td>
                  <td className="px-3 py-2 font-medium whitespace-nowrap">
                    <RowButton expanded={isOpen}>{row.case_id}</RowButton>
                  </td>
                  <td className="px-3 py-2">
                    {row.combined == null ? "–" : fmt.pct(row.combined)}
                    {row.hard_pass === false && <Badge tone="bad">gate failed</Badge>}
                  </td>
                  {cols.map((c) => {
                    const s = row.scores?.[c];
                    return (
                      <td key={c} className="px-2 py-2" title={s ? `${c}: ${s.value ?? s.score}` : ""}>
                        {s == null ? (
                          ""
                        ) : s.passed == null ? (
                          <span className="text-muted">{s.score != null ? fmt.pct(s.score) : "–"}</span>
                        ) : s.passed ? (
                          <Check size={14} className="text-ok" role="img" aria-label="passed" />
                        ) : (
                          <X size={14} className="text-bad" role="img" aria-label="failed" />
                        )}
                      </td>
                    );
                  })}
                  <td className="px-3 py-2 text-xs text-muted max-w-xs truncate">
                    {t ? (typeof t.response === "object" ? (t.response?.summary ?? JSON.stringify(t.response)) : String(t.response)) : ""}
                  </td>
                </tr>
                {isOpen && (
                  <tr className="border-t border-line bg-sunken/40">
                    <td colSpan={cols.length + 4} className="p-4">
                      {t ? (
                        <div className="grid lg:grid-cols-2 gap-4">
                          <div className="space-y-3 min-w-0">
                            <div>
                              <div className="text-xs text-muted mb-1">Request (case)</div>
                              <JsonView value={t.request} className="max-h-64" />
                            </div>
                            <div>
                              <div className="text-xs text-muted mb-1">Response</div>
                              <JsonView value={t.response} className="max-h-80" />
                            </div>
                            <div className="text-xs text-muted">
                              Trace <span className="font-mono">{t.trace_id}</span> · {t.state} · {fmt.ms(t.latency_ms)}
                            </div>
                          </div>
                          <div className="min-w-0">
                            <div className="text-xs text-muted mb-1">Assessments ({t.assessments.length})</div>
                            <div className="space-y-2">
                              {t.assessments
                                .filter((a) => a.value != null || a.rationale)
                                .map((a, i: number) => (
                                  <div key={i} className="rounded-lg border border-line bg-panel p-2.5">
                                    <div className="flex items-center justify-between gap-2">
                                      <span className="font-mono text-xs">{a.name}</span>
                                      <span className="flex items-center gap-1.5">
                                        <Badge>{a.source ?? a.kind}</Badge>
                                        <AssessmentValue value={a.value} />
                                      </span>
                                    </div>
                                    {a.rationale && <div className="text-xs text-muted mt-1.5 whitespace-pre-wrap">{a.rationale}</div>}
                                    {a.error && <div className="text-xs text-bad mt-1">{a.error}</div>}
                                  </div>
                                ))}
                              {t.assessments.length === 0 && (
                                <div className="text-sm text-muted">
                                  No assessments on this trace; per-criterion scores are in the row above (Unity Catalog).
                                </div>
                              )}
                            </div>
                          </div>
                        </div>
                      ) : (
                        <div className="text-sm text-muted">{traces == null ? "Loading trace…" : "No trace found for this case."}</div>
                      )}
                    </td>
                  </tr>
                )}
              </Fragment>
            );
          })}
          {rows.length === 0 && (
            <tr>
              <td colSpan={cols.length + 4}>
                <Empty>No per-case results.</Empty>
              </td>
            </tr>
          )}
        </tbody>
      </table>
      {control}
    </Card>
  );
}

function AssessmentValue({ value }: { value: unknown }) {
  const v = String(value).toLowerCase();
  if (["true", "yes", "pass", "1", "1.0"].includes(v)) return <Badge tone="ok">{String(value)}</Badge>;
  if (["false", "no", "fail", "0", "0.0"].includes(v)) return <Badge tone="bad">{String(value)}</Badge>;
  return <Badge tone="accent">{typeof value === "object" ? JSON.stringify(value).slice(0, 40) : String(value).slice(0, 40)}</Badge>;
}

function Compare({ ids, onBack, onOpen }: { ids: string[]; onBack: () => void; onOpen: (id: string) => void }) {
  const [runs, setRuns] = useState<EvalRunDetail[] | null>(null);
  const [error, setError] = useState<unknown>(null);
  useEffect(() => {
    Promise.all(ids.map((id) => api.evalRun(id)))
      .then(setRuns)
      .catch((e) => setError(e));
  }, [ids.join(",")]);
  const criteria = useMemo(
    () => Array.from(new Set((runs ?? []).flatMap((r) => r.criteria.map((c) => `${c.kind}:${c.criterion}`)))),
    [runs],
  );
  const caseIds = useMemo(() => Array.from(new Set((runs ?? []).flatMap((r) => r.per_case.map((c) => c.case_id)))).sort(), [runs]);
  const metric = (r: EvalRunDetail, k: string) => r.mlflow?.metrics?.[k];
  const cases = usePagination(caseIds, [ids.join(",")]);

  return (
    <Page
      title="Compare runs"
      subtitle="The same cases, side by side"
      actions={
        <button onClick={onBack} className={btn.back}>
          <ArrowLeft size={15} /> All runs
        </button>
      }
    >
      <ErrorNotice error={error} className="mb-4" />
      {!runs && !error && (
        <div className="text-sm text-muted">
          <Loader2 size={14} className="inline animate-spin mr-2" />
          Loading runs…
        </div>
      )}
      {runs && (
        <Card className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead>
              <tr className="text-xs text-muted">
                <th className="text-left font-medium px-4 py-2">Metric</th>
                {runs.map((r) => (
                  <th key={r.run.run_id} className="text-left font-medium px-4 py-2">
                    <button onClick={() => onOpen(r.run.run_id)} className={btn.link}>
                      {ver(r.run.prompt_version)} · {r.run.model_key}
                    </button>
                    <div className="font-mono text-xs">{r.run.run_id.slice(0, 8)}</div>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {(
                [
                  ["Verdict", (r: EvalRunDetail) => <Badge tone={verdictTone(r.run.verdict)}>{r.run.verdict}</Badge>],
                  ["Cases", (r: EvalRunDetail) => r.run.cases],
                  ["Combined", (r: EvalRunDetail) => fmt.pct(r.run.combined_score)],
                  ["Hard gates", (r: EvalRunDetail) => fmt.pct(metric(r, "lighthouse/hard_gate_pass_rate"))],
                  ["Rubric", (r: EvalRunDetail) => fmt.pct(metric(r, "lighthouse/rubric_score"))],
                  ["Judges", (r: EvalRunDetail) => fmt.pct(metric(r, "lighthouse/judge_score"))],
                  ["Golden dataset", (r: EvalRunDetail) => r.run.dataset_version],
                  ["Eval spec", (r: EvalRunDetail) => r.run.scorer_version],
                ] as [string, (r: EvalRunDetail) => ReactNode][]
              ).map(([label, f]) => (
                <tr key={label} className="border-t border-line">
                  <td className="px-4 py-2 text-muted">{label}</td>
                  {runs.map((r) => (
                    <td key={r.run.run_id} className="px-4 py-2">
                      {f(r)}
                    </td>
                  ))}
                </tr>
              ))}
              <tr className="border-t border-line bg-sunken/50">
                <td colSpan={runs.length + 1} className="px-4 py-1.5 text-xs text-muted">
                  Pass rate per criterion
                </td>
              </tr>
              {criteria.map((c) => (
                <tr key={c} className="border-t border-line">
                  <td className="px-4 py-2">
                    <Badge>{c.split(":")[0]}</Badge> {c.split(":")[1]}
                  </td>
                  {runs.map((r) => {
                    const x = r.criteria.find((y) => `${y.kind}:${y.criterion}` === c);
                    return (
                      <td key={r.run.run_id} className="px-4 py-2">
                        {x ? fmt.pct(x.pass_rate ?? x.mean_score) : "–"}
                      </td>
                    );
                  })}
                </tr>
              ))}
              <tr className="border-t border-line bg-sunken/50">
                <td colSpan={runs.length + 1} className="px-4 py-1.5 text-xs text-muted">
                  Combined score per case
                </td>
              </tr>
              {cases.visible.map((id) => (
                <tr key={id} className="border-t border-line">
                  <td className="px-4 py-2 font-medium">{id}</td>
                  {runs.map((r) => {
                    const x = r.per_case.find((y) => y.case_id === id);
                    return (
                      <td key={r.run.run_id} className="px-4 py-2">
                        {x ? (
                          <>
                            {x.combined == null ? "–" : fmt.pct(x.combined)}
                            {x.failed.length > 0 && <span className="text-xs text-bad ml-2">{x.failed.join(", ")}</span>}
                          </>
                        ) : (
                          "–"
                        )}
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
          {caseIds.length > 0 && (
            <>
              {cases.control}
              <div className="px-3 pb-2 text-xs text-muted text-right">
                Pages apply to the per-case rows; summary and criteria stay on every page.
              </div>
            </>
          )}
        </Card>
      )}
    </Page>
  );
}
