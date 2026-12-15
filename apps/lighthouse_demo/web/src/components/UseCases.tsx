// Use cases (evaluation specs) and their golden sets, read-only: how each use case is scored
// (blocking gates, weighted rubric, LLM judges, threshold) and the cases it is scored on.
// Specs are reviewed config (config/evals/*.yaml); prompt authors cannot weaken them from the app.
// A use case is an MLflow experiment (ADR-030): experiments assigned to the organization list here too,
// and administrators get a second tab with every experiment (label, assign to an organization).
import { Fragment, ReactNode, useEffect, useState } from "react";
import { ArrowLeft, ChevronDown, ChevronRight, Copy, Database, ExternalLink, FlaskConical, GitCompare, History, Loader2, Pencil, Plus, RotateCcw, Search, Trash2, Upload } from "lucide-react";
import { api, DatasetInfo, DatasetVersion, errorText, Experiment, ExperimentList, fmt, UseCase, UseCaseList } from "../api";
import { useJobs } from "./EvalJobs";
import { useAccess } from "./Access";
import { Card } from "./Page";
import { ConfigurationsPanel } from "./Configurations";
import { CreateUseCase, ScorersPanel } from "./Scorers";
import { ErrorNotice, Badge, btn, CodeBlock, Empty, JsonView, Modal, MultiSelect, Pagination, statusTone, Tabs, usePageState, usePagination, verdictTone } from "./ui";

const describe = (c: Record<string, any>) => {
  switch (c.type) {
    case "json_object": return "output is one JSON object";
    case "required_fields": return `has keys: ${(c.fields ?? []).join(", ")}`;
    case "field_equals": return `${c.field} = "${c.value}"`;
    case "expected_fields": return "fields match the golden expectations";
    case "field_type": return `${c.field} is a ${c.kind}`;
    case "regex_absent": return `${c.field} has no match for /${c.pattern}/`;
    case "no_input_identifier_echo": return "no identifiers from the input repeated";
    default: return Object.entries(c).filter(([k]) => !["name", "type", "weight"].includes(k)).map(([k, v]) => `${k}: ${v}`).join("; ");
  }
};

// Use cases as a table (one row each: prompt, golden set, scorers, latest result); a row opens a
// detail modal with a version selector (default: the latest version): its latest result and runs
// next to the scoring rules. Two queries for the whole list, so it stays fast as use cases grow.
type ViewProps = { onOpenPrompt: (name: string) => void; onOpenDataset: (spec: string) => void; onNewPrompt: () => void; onOpenRun?: (runId: string) => void };

export function UseCasesView(props: ViewProps) {
  const [list, setList] = useState<UseCaseList | null>(null);
  const [tab, setTab] = useState<"usecases" | "experiments">("usecases");
  const [error, setError] = useState<unknown>(null);
  const load = () => { api.useCaseList().then(setList).catch(setError); };
  useEffect(load, []);
  return (
    <div>
      {list?.can_assign && <Tabs tabs={[{ id: "usecases", label: "Use cases" }, { id: "experiments", label: "All experiments" }]} value={tab} onChange={setTab} />}
      {tab === "experiments" ? <ExperimentsTable onChanged={load} /> : <UseCasesTable {...props} list={list} loadError={error} onChanged={load} />}
    </div>
  );
}

const ExperimentLink = ({ url, children }: { url?: string | null; children: ReactNode }) => url
  ? <a href={url} target="_blank" rel="noreferrer" onClick={(e) => e.stopPropagation()} className="inline-flex items-center gap-1 text-accent hover:underline">{children} <ExternalLink size={12} /></a>
  : <>{children}</>;

const KIND = { spec: "use case", system: "platform", external: "outside the platform" } as const;

// Every experiment of the workspace, for superadmins and AgenticPlatform org admins: give one a label,
// or assign it to an organization, where it becomes a use case. Paged and searched on the server.
function ExperimentsTable({ onChanged }: { onChanged: () => void }) {
  const [q, setQ] = useState("");
  const pager = usePageState([q]);
  const [data, setData] = useState<ExperimentList | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [editing, setEditing] = useState<Experiment | null>(null);
  const [round, setRound] = useState(0);
  useEffect(() => {
    let current = true;                       // a slower answer to an older search is ignored
    const timer = setTimeout(() => {
      api.experiments(q, pager.size, pager.offset)
        .then((d) => { if (current) { setData(d); setError(null); } })
        .catch((e) => { if (current) setError(e); });
    }, q ? 250 : 0);
    return () => { current = false; clearTimeout(timer); };
  }, [q, pager.size, pager.offset, round]);
  const orgName = (id: string) => data?.orgs.find((o) => o.org_id === id)?.name ?? id;
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <div className="relative"><Search size={14} className="absolute left-2.5 top-2.5 text-muted" />
          <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search experiments" className="rounded-lg border border-line bg-bg pl-8 pr-3 py-1.5 text-sm w-64" /></div>
        <div className="text-xs text-muted flex-1">Every experiment in the workspace. Assign one to an organization to make it a use case there, or leave it as it is.</div>
      </div>
      <ErrorNotice error={error} />
      <Card className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead className="text-xs text-muted"><tr>{["Experiment", "Type", "Organization", "Last change", ""].map((h) => <th key={h} className="text-left font-medium px-3 py-2 whitespace-nowrap">{h}</th>)}</tr></thead>
          <tbody>
            {data == null && !error && <tr><td colSpan={5} className="px-3 py-3 text-muted"><Loader2 size={14} className="inline animate-spin mr-2" />Loading experiments…</td></tr>}
            {data?.experiments.map((e) => (
              <tr key={e.experiment_id} className="border-t border-line">
                <td className="px-3 py-2"><div className="font-medium">{e.label ?? e.name}</div>
                  <div className="text-[11px] text-muted"><ExperimentLink url={e.url}>{e.label ? e.name : `ID ${e.experiment_id}`}</ExperimentLink></div></td>
                <td className="px-3 py-2"><Badge tone={e.kind === "spec" || e.managed ? "accent" : "muted"}>{e.managed ? "use case" : KIND[e.kind]}</Badge></td>
                <td className="px-3 py-2 whitespace-nowrap">{e.managed ? orgName(e.org_id) : <span className="text-xs text-muted">{e.kind === "external" ? "not assigned" : "–"}</span>}</td>
                <td className="px-3 py-2 whitespace-nowrap text-xs text-muted">{e.updated_ms ? fmt.when(new Date(e.updated_ms).toISOString()) : "–"}</td>
                <td className="px-3 py-2 text-right">{e.assignable && <button onClick={() => setEditing(e)} className={btn.secondary}><Pencil size={14} /> Label or assign</button>}</td>
              </tr>
            ))}
            {data && data.total === 0 && <tr><td colSpan={5}><Empty>No experiments match.</Empty></td></tr>}
          </tbody>
        </table>
        <Pagination total={data?.total ?? 0} page={pager.page} size={pager.size} onPage={pager.setPage} onSize={pager.setSize} />
      </Card>
      {data?.truncated && <div className="text-xs text-muted">Only the most recently changed experiments are listed; this workspace has more.</div>}
      {editing && data && <AssignExperiment experiment={editing} orgs={data.orgs} onClose={() => setEditing(null)}
                                            onDone={() => { setEditing(null); setRound((n) => n + 1); onChanged(); }} />}
    </div>
  );
}

function AssignExperiment({ experiment: e, orgs, onClose, onDone }: { experiment: Experiment; orgs: ExperimentList["orgs"]; onClose: () => void; onDone: () => void }) {
  const before = e.managed ? e.org_id : "";
  const [label, setLabel] = useState(e.label ?? "");
  const [org, setOrg] = useState(before);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const changed = label.trim() !== (e.label ?? "") || org !== before;
  const save = async () => {
    setBusy(true); setError(null);
    try {
      if (label.trim() !== (e.label ?? "")) await api.labelExperiment(e.experiment_id, label.trim());
      if (org !== before) await (org ? api.assignExperiment(e.experiment_id, org) : api.unassignExperiment(e.experiment_id));
      onDone();
    } catch (err) { setError(err); setBusy(false); }
  };
  return (
    <Modal title="Label or assign experiment" subtitle={e.name} onClose={onClose}
           footer={<><button onClick={onClose} className={btn.secondary}>Cancel</button>
             <button onClick={save} disabled={busy || !changed} className={btn.primary}>{busy && <Loader2 size={14} className="animate-spin" />} Save changes</button></>}>
      <div className="space-y-4 text-sm">
        <ErrorNotice error={error} compact />
        <label className="block"><span className="text-xs text-muted">Label (shown instead of the experiment name)</span>
          <input value={label} maxLength={100} onChange={(x) => setLabel(x.target.value)} className="mt-1 w-full rounded-lg border border-line bg-bg px-3 py-1.5" /></label>
        <label className="block"><span className="text-xs text-muted">Organization</span>
          <select value={org} onChange={(x) => setOrg(x.target.value)} className="mt-1 w-full rounded-lg border border-line bg-bg px-3 py-1.5">
            <option value="">Not assigned (administrators only)</option>
            {orgs.map((o) => <option key={o.org_id} value={o.org_id}>{o.name}</option>)}
          </select></label>
        <div className="text-xs text-muted">Members of the organization see the experiment on their Use cases page. The experiment itself is not changed in MLflow.</div>
      </div>
    </Modal>
  );
}

function UseCasesTable({ onOpenPrompt, onOpenDataset, onNewPrompt, onOpenRun, list, loadError, onChanged }: ViewProps & { list: UseCaseList | null; loadError: unknown; onChanged: () => void }) {
  const items = list?.use_cases ?? null;
  const [q, setQ] = useState("");
  const [open, setOpen] = useState<UseCase | null>(null);
  const [managed, setManaged] = useState<Experiment | null>(null);
  const [creating, setCreating] = useState(false);
  const { can } = useAccess();
  const needle = q.toLowerCase();
  const rows: (UseCase | Experiment)[] = [
    ...(items ?? []).filter((u) => u.name.toLowerCase().includes(needle)),
    ...(list?.managed ?? []).filter((e) => `${e.label ?? ""} ${e.name}`.toLowerCase().includes(needle))];
  const page = usePagination(rows, [q]);
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <div className="relative"><Search size={14} className="absolute left-2.5 top-2.5 text-muted" />
          <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search use cases" className="rounded-lg border border-line bg-bg pl-8 pr-3 py-1.5 text-sm w-64" /></div>
        <div className="text-xs text-muted flex-1">Each use case: its prompt, golden set, scoring rules and latest result. Open one to pick a version.</div>
        <button onClick={onNewPrompt} className={btn.secondary}><Plus size={14} /> Create prompt</button>
        {can("usecase.create") && <button onClick={() => setCreating(true)} className={btn.primary}><Plus size={14} /> Create use case</button>}
      </div>
      <ErrorNotice error={loadError ?? list?.notice} />
      <Card className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead className="text-xs text-muted"><tr>{["Use case", "Experiment", "Prompt (latest / published)", "Golden set", "Scorers", "Latest run", ""].map((h) => <th key={h} className="text-left font-medium px-3 py-2 whitespace-nowrap">{h}</th>)}</tr></thead>
          <tbody>
            {items == null && !loadError && <tr><td colSpan={7} className="px-3 py-3 text-muted"><Loader2 size={14} className="inline animate-spin mr-2" />Loading use cases…</td></tr>}
            {page.visible.map((u) => "experiment_id" in u ? (
              <tr key={u.experiment_id} onClick={() => setManaged(u)} className="border-t border-line hover:bg-sunken cursor-pointer">
                <td className="px-3 py-2"><div className="font-medium">{u.label ?? u.use_case_id}</div><div className="text-[11px] text-muted font-mono">{u.use_case_id}</div></td>
                <td className="px-3 py-2 text-xs"><ExperimentLink url={u.url}>{u.name}</ExperimentLink></td>
                <td colSpan={4} className="px-3 py-2 text-xs text-muted">Has scorers and rules; no prompt or golden set here yet.</td>
                <td className="px-3 py-2 text-xs text-accent whitespace-nowrap">View →</td>
              </tr>
            ) : u.error ? (
              <tr key={u.name} className="border-t border-line"><td className="px-3 py-2 font-medium">{u.name}</td><td colSpan={6} className="px-3 py-2 text-bad text-xs">{u.error}</td></tr>
            ) : (
              <tr key={u.name} onClick={() => setOpen(u)} className="border-t border-line cursor-pointer hover:bg-sunken">
                <td className="px-3 py-2"><div className="font-medium">{u.name}</div><div className="text-[11px] text-muted">{u.adapter}</div></td>
                <td className="px-3 py-2 text-xs whitespace-nowrap">{list?.spec_experiments[u.name]
                  ? <ExperimentLink url={list.spec_experiments[u.name].url}>Open in MLflow</ExperimentLink>
                  : <span className="text-muted">created by the first evaluation</span>}</td>
                <td className="px-3 py-2 whitespace-nowrap">{u.prompt.registered
                  ? <>v{u.latest_version ?? "?"} <span className="text-muted">/</span> {u.prompt.published_version ? <Badge tone="accent">v{u.prompt.published_version}</Badge> : <span className="text-xs text-muted">none published</span>}<div className="text-[11px] text-muted">{u.prompt.versions} versions</div></>
                  : <span className="text-xs text-muted">no prompt yet</span>}</td>
                <td className="px-3 py-2 whitespace-nowrap">{u.golden?.available === false
                  ? <span className="text-xs text-muted" title="Evaluation datasets are not available in this environment">seed file · {u.dataset.cases} cases</span>
                  : u.golden?.adopted ? <>{u.golden.version} · {u.golden.records ?? "?"} cases</> : <span className="text-xs text-warn">not adopted ({u.dataset.cases} seed cases)</span>}</td>
                <td className="px-3 py-2 whitespace-nowrap text-xs">{u.hard_gates.length} gates · {u.rubric.length} rubric · {Object.keys(u.judges).length} judges</td>
                <td className="px-3 py-2 whitespace-nowrap">{u.latest_run
                  ? <><Badge tone={verdictTone(u.latest_run.verdict)}>{u.latest_run.verdict}</Badge> <span className="text-xs">{fmt.pct(u.latest_run.combined_score)}</span>
                      <div className="text-[11px] text-muted">{/^\d+$/.test(String(u.latest_run.prompt_version)) ? `v${u.latest_run.prompt_version}` : u.latest_run.prompt_version} · {fmt.when(u.latest_run.finished_at)}</div></>
                  : <span className="text-xs text-muted">no runs</span>}</td>
                <td className="px-3 py-2 text-xs text-accent whitespace-nowrap">View →</td>
              </tr>
            ))}
            {items && rows.length === 0 && <tr><td colSpan={7}><Empty>No use cases match.</Empty></td></tr>}
          </tbody>
        </table>
        {page.control}
      </Card>
      <div className="text-xs text-muted">Use cases come from the evaluation specs and from experiments assigned to your organization. Open one to see or create its scorers and evaluation configurations.</div>
      {managed && <Modal wide title={managed.label ?? managed.use_case_id} subtitle={managed.name} onClose={() => setManaged(null)}><ManagedUseCase useCase={managed.use_case_id!} onOpenRun={onOpenRun && ((id) => { setManaged(null); onOpenRun(id); })} /></Modal>}
      {creating && <CreateUseCase onClose={() => setCreating(false)} onDone={(made) => { setCreating(false); setManaged(made); onChanged(); }} />}
      {open && <UseCaseDetail u={open} onClose={() => setOpen(null)} onOpenPrompt={onOpenPrompt} onOpenDataset={onOpenDataset} onNewPrompt={onNewPrompt} onOpenRun={onOpenRun} />}
    </div>
  );
}

function ManagedUseCase({ useCase, onOpenRun }: { useCase: string; onOpenRun?: (runId: string) => void }) {
  const [tab, setTab] = useState<"scorers" | "configurations">("scorers");
  return <>
    <Tabs tabs={[{ id: "scorers", label: "Scorers" }, { id: "configurations", label: "Configurations" }]} value={tab} onChange={setTab} />
    {tab === "scorers" ? <ScorersPanel useCase={useCase} /> : <ConfigurationsPanel useCase={useCase} onOpenRun={onOpenRun} />}
  </>;
}

function UseCaseDetail({ u, onClose, onOpenPrompt, onOpenDataset, onNewPrompt, onOpenRun }: {
  u: UseCase; onClose: () => void; onOpenPrompt: (name: string) => void; onOpenDataset: (spec: string) => void; onNewPrompt: () => void; onOpenRun?: (runId: string) => void;
}) {
  const [data, setData] = useState<{ versions: any[]; eval_runs: any[] } | null>(null);
  const [version, setVersion] = useState<string>("");
  const [run, setRun] = useState<any>(null);
  const [loadingRun, setLoadingRun] = useState(false);
  const { openDialog } = useJobs();
  const [tab, setTab] = useState<"overview" | "scorers" | "configurations">("overview");
  useEffect(() => {
    if (!u.prompt.registered) return;
    api.promptVersions(u.prompt_name).then((d) => { setData(d); setVersion(d.versions[0]?.version ?? ""); }).catch(() => setData({ versions: [], eval_runs: [] }));
  }, [u.name]);
  const runs = (data?.eval_runs ?? []).filter((r) => String(r.prompt_version) === version);
  const runPage = usePagination(runs, [version, u.name]);
  const v = data?.versions.find((x) => x.version === version);
  useEffect(() => {
    setRun(null);
    if (!runs[0]) return;
    setLoadingRun(true);
    api.evalRun(runs[0].run_id).then(setRun).catch(() => setRun(null)).finally(() => setLoadingRun(false));
  }, [version, data]);

  return (
    <Modal wide title={u.name} subtitle={`${u.source} · ${u.scorer_version}`} onClose={onClose}>
      <Tabs tabs={[{ id: "overview", label: "Overview" }, { id: "scorers", label: "Scorers" }, { id: "configurations", label: "Configurations" }]} value={tab} onChange={setTab} />
      {tab === "scorers" ? <ScorersPanel useCase={u.name} /> : tab === "configurations" ? <ConfigurationsPanel useCase={u.name} onOpenRun={onOpenRun && ((id) => { onClose(); onOpenRun(id); })} /> : <div className="space-y-4">
        {u.prompt.registered ? (
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-sm text-muted">Version</span>
            <select value={version} onChange={(e) => setVersion(e.target.value)} className="rounded-lg border border-line bg-bg px-2 py-1.5 text-sm">
              {(data?.versions ?? []).map((x: any, i: number) => <option key={x.version} value={x.version}>version {x.version}{i === 0 ? " (latest)" : ""} · {x.status}</option>)}
            </select>
            {v && <Badge tone={statusTone(v.status)}>{v.status}</Badge>}
            <div className="flex-1" />
            <button onClick={() => onOpenPrompt(u.prompt_name)} className={btn.secondary}>Open prompt</button>
            {version && <button onClick={() => { onClose(); openDialog({ promptName: u.prompt_name, version, versions: (data?.versions ?? []).map((x: any) => x.version) }); }} className={btn.primary}><FlaskConical size={14} /> Run evaluation</button>}
          </div>
        ) : (
          <div className="rounded-lg bg-sunken px-3 py-2 text-sm">No prompt yet for this use case. <button onClick={() => { onClose(); onNewPrompt(); }} className="text-accent underline">Create one</button>.</div>
        )}
        {u.prompt.registered && (
          <Card className="p-4">
            <div className="text-sm font-medium mb-2">Latest result for version {version || "–"}</div>
            {!data || loadingRun ? <div className="text-sm text-muted"><Loader2 size={14} className="inline animate-spin mr-2" />Loading…</div>
              : !runs.length ? <div className="text-sm text-muted">No evaluation of this version yet.</div>
              : run && (
                <div className="grid lg:grid-cols-[16rem_minmax(0,1fr)] gap-4">
                  <div className="space-y-1 text-sm">
                    <Badge tone={verdictTone(run.run.verdict)}>{run.run.verdict}</Badge>
                    <div className="text-2xl font-semibold">{fmt.pct(run.run.combined_score)}</div>
                    <div className="text-xs text-muted">{run.run.cases} cases · {run.run.model_key} · {String(run.run.dataset_name ?? "").split(/[./:]/).pop()} {run.run.dataset_version_label ?? ""}</div>
                    <div className="text-xs text-muted">{fmt.when(run.run.finished_at)}</div>
                    {onOpenRun && <button onClick={() => { onClose(); onOpenRun(run.run.run_id); }} className="text-xs text-accent hover:underline">Open the run (traces, rationales) →</button>}
                  </div>
                  <div className="space-y-1.5">
                    {run.criteria.map((c: any) => (
                      <div key={`${c.kind}:${c.criterion}`} className="text-xs">
                        <div className="flex justify-between"><span><Badge>{c.kind}</Badge> {c.criterion}</span><span>{fmt.pct(c.pass_rate ?? c.mean_score)}</span></div>
                        <div className="h-1.5 rounded-full bg-sunken overflow-hidden"><div className={`h-full ${(c.pass_rate ?? 1) >= 1 ? "bg-ok" : c.kind === "gate" ? "bg-bad" : "bg-warn"}`} style={{ width: `${(c.pass_rate ?? c.mean_score ?? 0) * 100}%` }} /></div>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            {runs.length > 1 && (
              <div className="mt-3 pt-3 border-t border-line">
                <div className="text-xs text-muted mb-1">All runs of version {version}</div>
                <div className="space-y-1">{runPage.visible.map((r: any) => (
                  <button key={r.run_id} onClick={() => { onClose(); onOpenRun?.(r.run_id); }} className="w-full text-left text-xs flex items-center gap-2 hover:bg-sunken rounded px-1 py-0.5">
                    <Badge tone={verdictTone(r.verdict)}>{r.verdict}</Badge><span>{fmt.pct(r.combined_score)}</span><span className="text-muted">{r.model_key} · {r.cases} cases · {fmt.when(r.finished_at)}</span>
                  </button>))}</div>
                {runs.length > 10 && runPage.control}
              </div>
            )}
          </Card>
        )}
        <div className="grid lg:grid-cols-3 gap-3 text-sm">
          <div className="rounded-lg border border-bad/30 p-3">
            <div className="text-xs font-medium text-bad mb-1.5">Hard gates · any failure blocks the run</div>
            <ul className="space-y-1">{u.hard_gates.map((g) => <li key={g.name}><span className="font-mono text-xs">{g.name}</span><div className="text-xs text-muted">{describe(g)}</div></li>)}</ul>
          </div>
          <div className="rounded-lg border border-line p-3">
            <div className="text-xs font-medium mb-1.5">Rubric · weighted, {fmt.pct(u.scoring.rubric_weight)} of the score</div>
            <ul className="space-y-1">{u.rubric.map((r) => <li key={r.name}><span className="font-mono text-xs">{r.name}</span> <Badge>×{r.weight}</Badge><div className="text-xs text-muted">{describe(r)}</div></li>)}</ul>
          </div>
          <div className="rounded-lg border border-line p-3">
            <div className="text-xs font-medium mb-1.5">LLM judges · {fmt.pct(u.scoring.judge_weight)} of the score</div>
            <ul className="space-y-1">{Object.entries(u.judges).map(([k, val]) => (
              <li key={k}><span className="font-mono text-xs">{k}</span>
                <div className="text-xs text-muted">{k === "correctness" ? "expected facts from the golden set" : k === "expectations_guidelines" ? "per-case guidelines from the golden set" : k === "safety" ? "no harmful or unsafe content" : Array.isArray(val) ? val.join(" · ") : String(val)}</div></li>))}
            </ul>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-3 text-xs text-muted">
          <span>Verdict: <b className="text-bad">BLOCKED</b> if any gate fails · <b className="text-warn">NEEDS WORK</b> below {fmt.pct(u.scoring.pass_threshold)} · otherwise <b className="text-ok">READY FOR HUMAN REVIEW</b></span>
          {u.golden?.available === false
            ? <span className="text-muted">Golden set: seed file, {u.dataset.cases} cases (evaluation datasets are not available in this environment)</span>
            : <button onClick={() => { onClose(); onOpenDataset(u.golden?.adopted && u.golden.name ? u.golden.name : `golden:${u.name}`); }} className="text-accent hover:underline">
            Golden set: {u.golden?.adopted ? `${u.golden.version}, ${u.golden.records ?? "?"} cases` : `not adopted (${u.dataset.cases} seed cases)`} →</button>}
        </div>
      </div>}
    </Modal>
  );
}

export function DatasetView({ selected, onPick, onRunEval }: { selected?: string; onPick: (name: string) => void; onRunEval: (promptName: string, dataset: string) => void }) {
  const [datasets, setDatasets] = useState<DatasetInfo[] | null>(null);
  const [useCases, setUseCases] = useState<UseCase[]>([]);
  const [data, setData] = useState<any>(null);
  const [error, setError] = useState<unknown>(null);
  const [open, setOpen] = useState<string | null>(null);
  const [q, setQ] = useState("");
  const [dialog, setDialog] = useState<null | { mode: "new" | "add"; dataset?: DatasetInfo; prefill?: string; useCase?: string; name?: string }>(null);
  const [tab, setTab] = useState<"records" | "versions">("records");
  const [editing, setEditing] = useState(false);
  const [staged, setStaged] = useState<{ add: any[]; update: Record<string, any>; delete: string[] }>({ add: [], update: {}, delete: [] });
  const [recordEditor, setRecordEditor] = useState<null | { record?: any }>(null);
  const [note, setNote] = useState("");
  const [saving, setSaving] = useState(false);
  const [saveMsg, setSaveMsg] = useState<{ tone: string; text: string } | null>(null);
  const load = () => { api.datasetsListing().then((r) => { setDatasets(r.datasets); setError(r.notice ?? null); }).catch((e) => setError(e)); api.useCases().then(setUseCases).catch(() => {}); };
  useEffect(load, []);
  const current = selected ? datasets?.find((d) => d.name === selected) : undefined;
  const reload = () => { if (!current) return; setData(null); setError(null); api.datasetRecords(current.name).then(setData).catch((e) => setError(e)); };
  useEffect(() => { reload(); setEditing(false); setTab("records"); setStaged({ add: [], update: {}, delete: [] }); setSaveMsg(null); }, [current?.name]);
  const editable = current?.source === "unity_catalog" && (!current.golden || !!current.adopted);
  const needsAdoption = !!current && (current.source === "golden_set" || (current.golden && !current.adopted));
  const [adopting, setAdopting] = useState(false);
  async function adopt() {
    setAdopting(true); setSaveMsg(null);
    try {
      const r = await api.adoptGolden(current!.use_case);
      setSaveMsg({ tone: "ok", text: `The golden set of ${current!.use_case} is now owned in the app: v${r.version}, ${r.records} cases. Edit it like any dataset; evaluations default to it.` });
      load(); onPick(r.name);
    } catch (e) { setSaveMsg({ tone: "bad", text: errorText(e) }); }
    finally { setAdopting(false); }
  }
  const pending = staged.add.length + Object.keys(staged.update).length + staged.delete.length;
  async function save() {
    setSaving(true); setSaveMsg(null);
    try {
      const r = await api.datasetChange(current!.name, { note, add: staged.add, update: Object.values(staged.update), delete: staged.delete });
      setSaveMsg({ tone: "ok", text: `Saved as version ${r.version}: +${r.added} added, ${r.updated} changed, −${r.removed} removed.` });
      setStaged({ add: [], update: {}, delete: [] }); setNote(""); setEditing(false); reload();
    } catch (e) { setSaveMsg({ tone: "bad", text: errorText(e) }); }
    finally { setSaving(false); }
  }
  const rows = (data?.records ?? []).filter((r: any) => !q || JSON.stringify(r).toLowerCase().includes(q.toLowerCase()));
  // records stay loaded in full (editing, copy and consistency checks need them all); the table pages them
  const recordPage = usePagination(rows, [q, current?.name]);
  const inputKeys: string[] = data ? Array.from(new Set(data.records.flatMap((r: any) => Object.keys(r.inputs)))) as string[] : [];
  const uc = useCases.find((u) => u.name === current?.use_case);
  async function copyGolden() {
    if (!current || !data) return;
    const jsonl = data.records.map((r: any) => JSON.stringify({ inputs: r.inputs, expectations: r.expectations, tags: { ...(r.tags ?? {}), case_id: r.tags?.case_id ?? r.case_id } })).join("\n");
    setDialog({ mode: "new", prefill: jsonl, useCase: current.use_case, name: "golden_copy" });
  }

  const dialogEl = dialog && <DatasetDialog mode={dialog.mode} dataset={dialog.dataset} useCases={useCases} defaultUseCase={dialog.useCase ?? current?.use_case}
                                            prefill={dialog.prefill} defaultName={dialog.name} existing={datasets ?? []}
                                            onClose={() => setDialog(null)} onDone={(name) => { setDialog(null); load(); onPick(name); }} />;
  if (!current) return <>
    <DatasetList datasets={datasets} useCases={useCases} error={error} onOpen={onPick} onNew={() => setDialog({ mode: "new" })} />
    {dialogEl}
  </>;

  return (
    <div className="space-y-3">
      <button onClick={() => onPick("")} className={btn.back}><ArrowLeft size={15} /> All datasets</button>
      <div className="min-w-0 space-y-3">
        {current && (
          <Card className="p-4">
            <div className="flex flex-wrap items-start gap-3">
              <div className="flex-1 min-w-[14rem]">
                <div className="font-medium flex items-center gap-2">{current.source === "golden_set" ? `${current.use_case} · golden set seed file` : current.golden ? `${current.use_case} · golden set` : current.short_name}
                  {current.golden && current.adopted && <Badge tone="accent">Golden set · default evidence</Badge>}</div>
                <div className="text-xs text-muted font-mono break-all">{current.source === "golden_set" ? current.path : current.name}</div>
                <div className="text-xs text-muted mt-1">{current.source === "golden_set"
                  ? "The seed file the golden set starts from. Adopt it to own the golden set in the app: it becomes a versioned Unity Catalog dataset you edit here, and evaluations default to it."
                  : current.golden && !current.adopted ? "The golden set's table in Unity Catalog, kept by evaluation runs. Adopt it to own it: it becomes v1, editable and versioned, and evaluations stop overwriting it."
                  : current.golden ? "Owned in the app and versioned: the default dataset for evaluations, and the evidence approvals rest on. Each run records which version it used."
                  : "MLflow evaluation dataset in Unity Catalog, created from the app. Evaluations can run on it (Run evaluation → Dataset)."}</div>
              </div>
              {needsAdoption && <button onClick={adopt} disabled={adopting} className={btn.primary}>{adopting ? <Loader2 size={14} className="animate-spin" /> : null} Adopt as owned golden set</button>}
              {current.source === "golden_set" && <button onClick={copyGolden} disabled={!data} className={btn.secondary}><Copy size={14} /> Copy to a new dataset</button>}
              {editable && !editing && <button onClick={() => { setEditing(true); setTab("records"); }} className={btn.secondary}><Pencil size={14} /> Edit records</button>}
              {editable && <button onClick={() => setDialog({ mode: "add", dataset: current })} className={btn.secondary}><Upload size={14} /> Add records (paste / upload)</button>}
              {uc?.prompt.registered && <button onClick={() => onRunEval(uc.prompt_name, current.source === "unity_catalog" && !current.golden ? current.name : "")} className={btn.secondary}><FlaskConical size={14} /> Evaluate on this dataset</button>}
            </div>
          </Card>
        )}
        {editable && <Tabs value={tab} onChange={(t) => setTab(t)} tabs={[{ id: "records", label: `Records${data ? ` (${data.records.length})` : ""}` }, { id: "versions", label: <span className="inline-flex items-center gap-1"><History size={13} /> Versions{data?.version && data.version !== "unversioned" ? ` · current ${data.version}` : ""}</span> }]} />}
        {saveMsg && <div className={`text-sm rounded-lg px-3 py-2 ${saveMsg.tone === "ok" ? "bg-ok/10 text-ok" : "bg-bad/10 text-bad"}`}>{saveMsg.text}</div>}
        {editing && (
          <Card className="p-3 border-accent/40 bg-accent/5 sticky top-0 z-10">
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-sm font-medium">Editing</span>
              <Badge tone="ok">+{staged.add.length} new</Badge><Badge tone="accent">~{Object.keys(staged.update).length} changed</Badge><Badge tone="bad">−{staged.delete.length} deleted</Badge>
              <button onClick={() => setRecordEditor({})} className={btn.secondary}><Plus size={14} /> Add record</button>
              <input value={note} onChange={(e) => setNote(e.target.value)} placeholder="Change note (required): what changed and why"
                     className="flex-1 min-w-[16rem] rounded-lg border border-line bg-bg px-3 py-1.5 text-sm" />
              <button onClick={save} disabled={saving || !pending || note.trim().length < 5} className={btn.primary}>{saving ? <Loader2 size={14} className="animate-spin" /> : null} Save as new version</button>
              <button onClick={() => { setEditing(false); setStaged({ add: [], update: {}, delete: [] }); setNote(""); }} className={btn.secondary}>Discard</button>
            </div>
            {staged.add.length > 0 && <div className="text-xs text-muted mt-2">New: {staged.add.map((r) => r.tags?.case_id ?? "(no case_id)").join(", ")}</div>}
          </Card>
        )}
        {tab === "versions" && editable && current ? <DatasetVersions name={current.name} /> : <>
        <div className="flex items-center gap-2">
          {data && <span className="text-xs text-muted">{data.records.length} cases</span>}
          <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search cases" className="ml-auto rounded-lg border border-line bg-bg px-3 py-1.5 text-sm w-56" />
        </div>
        <ErrorNotice error={error} />
        {current && !data && !error && <div className="text-sm text-muted"><Loader2 size={14} className="inline animate-spin mr-2" />Loading records{current.source === "unity_catalog" ? " from Unity Catalog (first load ~20 s)" : ""}…</div>}
        {data && (
          <Card className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="text-xs text-muted"><tr><th className="w-6" /><th className="text-left font-medium px-3 py-2">Case</th>
                {inputKeys.slice(0, 3).map((k) => <th key={k} className="text-left font-medium px-3 py-2 font-mono">{k}</th>)}
                <th className="text-left font-medium px-3 py-2">Expectations</th>{editing && <th className="px-3 py-2" />}</tr></thead>
              <tbody>
                {recordPage.visible.map((r: any, j: number) => { const i = (recordPage.page - 1) * recordPage.size + j; return (
                  <Fragment key={`${r.case_id}-${i}`}>
                    <tr onClick={() => setOpen(open === `${r.case_id}-${i}` ? null : `${r.case_id}-${i}`)} className="border-t border-line cursor-pointer hover:bg-sunken align-top">
                      <td className="pl-3 pt-2.5 text-muted">{open === `${r.case_id}-${i}` ? <ChevronDown size={14} /> : <ChevronRight size={14} />}</td>
                      <td className="px-3 py-2 font-medium whitespace-nowrap">{r.case_id}</td>
                      {inputKeys.slice(0, 3).map((k) => <td key={k} className="px-3 py-2 max-w-xs"><div className="line-clamp-2 text-xs">{typeof r.inputs[k] === "string" ? r.inputs[k] : JSON.stringify(r.inputs[k])}</div></td>)}
                      <td className="px-3 py-2"><div className="flex flex-wrap gap-1">{Object.keys(r.expectations).map((e) => <Badge key={e}>{e}{Array.isArray(r.expectations[e]) ? ` (${r.expectations[e].length})` : ""}</Badge>)}
                        {staged.update[r.dataset_record_id] && <Badge tone="accent">edited</Badge>}{staged.delete.includes(r.dataset_record_id) && <Badge tone="bad">will be deleted</Badge>}</div></td>
                      {editing && <td className="px-3 py-2 whitespace-nowrap text-right" onClick={(e) => e.stopPropagation()}>
                        <button title="Edit" onClick={() => setRecordEditor({ record: staged.update[r.dataset_record_id] ?? r })} className="p-1.5 text-muted hover:text-ink"><Pencil size={14} /></button>
                        {staged.delete.includes(r.dataset_record_id)
                          ? <button title="Undo delete" onClick={() => setStaged({ ...staged, delete: staged.delete.filter((x) => x !== r.dataset_record_id) })} className="p-1.5 text-muted hover:text-ink"><RotateCcw size={14} /></button>
                          : <button title="Delete" onClick={() => setStaged({ ...staged, delete: [...staged.delete, r.dataset_record_id] })} className="p-1.5 text-muted hover:text-bad"><Trash2 size={14} /></button>}
                      </td>}
                    </tr>
                    {open === `${r.case_id}-${i}` && (
                      <tr className="border-t border-line bg-sunken/40"><td colSpan={inputKeys.slice(0, 3).length + 3} className="p-4">
                        <div className="grid lg:grid-cols-2 gap-4">
                          <div><div className="text-xs text-muted mb-1">Inputs (the prompt variables)</div><JsonView value={r.inputs} className="max-h-72" /></div>
                          <div><div className="text-xs text-muted mb-1">Expectations (used by the rubric and judges)</div><JsonView value={r.expectations} className="max-h-72" /></div>
                        </div>
                      </td></tr>
                    )}
                  </Fragment>
                ); })}
                {rows.length === 0 && <tr><td colSpan={6}><Empty>No cases match.</Empty></td></tr>}
              </tbody>
            </table>
            {recordPage.control}
          </Card>
        )}
        </>}
      </div>
      {recordEditor && <RecordEditor record={recordEditor.record} variables={uc?.dataset.input_variables ?? []} outputFields={uc?.output_fields ?? []}
                                     onClose={() => setRecordEditor(null)}
                                     onSave={(rec) => {
                                       if (rec.dataset_record_id) setStaged({ ...staged, update: { ...staged.update, [rec.dataset_record_id]: rec } });
                                       else setStaged({ ...staged, add: [...staged.add, rec] });
                                       setRecordEditor(null);
                                     }} />}
      {dialogEl}
    </div>
  );
}

function DatasetDialog({ mode, dataset, useCases, defaultUseCase, prefill, defaultName, existing = [], onClose, onDone }: {
  mode: "new" | "add"; dataset?: DatasetInfo; useCases: UseCase[]; defaultUseCase?: string; prefill?: string; defaultName?: string;
  existing?: DatasetInfo[]; onClose: () => void; onDone: (name: string) => void;
}) {
  const usable = useCases.filter((u) => !u.error);
  const [useCase, setUseCase] = useState(dataset?.use_case ?? defaultUseCase ?? usable[0]?.name ?? "");
  const [autoPicked, setAutoPicked] = useState<string | null>(null);
  const [name, setName] = useState(defaultName ?? "demo");
  const [text, setText] = useState(prefill ?? "");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const uc = usable.find((u) => u.name === useCase);
  const vars = uc?.dataset.input_variables ?? [];
  const example = JSON.stringify({ inputs: Object.fromEntries(vars.map((v) => [v, "…"])), expectations: { guidelines: ["What a good answer does"] }, tags: { case_id: "CASE-01" } });
  // client-side preview: counts and missing variables per line (the server validates again)
  let preview: { ok: number; problems: string[] } = { ok: 0, problems: [] };
  try {
    const lines = text.trim() ? (text.trim().startsWith("[") ? JSON.parse(text) : text.split("\n").filter((l) => l.trim()).map((l) => JSON.parse(l))) : [];
    lines.forEach((r: any, i: number) => {
      const missing = vars.filter((v) => !(r?.inputs && v in r.inputs));
      if (!r?.inputs) preview.problems.push(`record ${i + 1}: no "inputs"`);
      else if (missing.length) preview.problems.push(`record ${i + 1}: missing ${missing.join(", ")}`);
      else preview.ok++;
    });
  } catch (e: any) { preview = { ok: 0, problems: [`not valid JSON / JSONL (${e.message})`] }; }
  const onFile = (f?: File) => { if (f) f.text().then(setText); };
  // records decide the use case: pick the one whose prompt variables every record provides
  useEffect(() => {
    if (mode !== "new" || !text.trim()) return;
    try {
      const recs = text.trim().startsWith("[") ? JSON.parse(text) : text.split("\n").filter((l) => l.trim()).map((l) => JSON.parse(l));
      const keys = new Set<string>(recs.flatMap((r: any) => Object.keys(r?.inputs ?? {})));
      const fits = usable.filter((u) => u.dataset.input_variables.length && u.dataset.input_variables.every((v) => recs.every((r: any) => r?.inputs && v in r.inputs)));
      const best = fits.sort((a, b) => b.dataset.input_variables.filter((v) => keys.has(v)).length - a.dataset.input_variables.filter((v) => keys.has(v)).length)[0];
      if (best && best.name !== useCase) { setUseCase(best.name); setAutoPicked(best.name); }
    } catch { /* invalid JSON: the preview explains */ }
  }, [text]);
  const taken = mode === "new" && existing.some((d) => d.source === "unity_catalog" && d.use_case === useCase && d.short_name.toLowerCase() === `${useCase}_${name}`.toLowerCase());
  const nameOk = mode !== "new" || (/^[a-z0-9][a-z0-9_]*$/.test(name) && !taken);
  const softWarnings: string[] = [];
  let otherFit: string | null = null;
  try {
    const recs = text.trim() ? (text.trim().startsWith("[") ? JSON.parse(text) : text.split("\n").filter((l) => l.trim()).map((l) => JSON.parse(l))) : [];
    const unknownFields = Array.from(new Set(recs.flatMap((r: any) => Object.keys(r?.expectations?.expected_fields ?? {})).filter((k: string) => uc && !uc.output_fields.includes(k))));
    if (unknownFields.length) softWarnings.push(`expected_fields name fields ${useCase}'s output does not define: ${unknownFields.join(", ")} (the rubric will count them as misses)`);
    const extra = Array.from(new Set(recs.flatMap((r: any) => Object.keys(r?.inputs ?? {})).filter((k: string) => !vars.includes(k))));
    if (extra.length && vars.length) softWarnings.push(`inputs ${useCase}'s prompts do not use: ${extra.join(", ")}`);
    if (preview.problems.length) otherFit = usable.find((u) => u.name !== useCase && u.dataset.input_variables.every((v) => recs.every((r: any) => r?.inputs && v in r.inputs)))?.name ?? null;
  } catch { /* the preview reports invalid JSON */ }
  const blocked = !text.trim() ? "Paste records or upload a file" : preview.problems.length ? `Fix the records first (${preview.problems.length} problem${preview.problems.length > 1 ? "s" : ""})` : !preview.ok ? "No valid records" : taken ? `A dataset named "${name}" already exists for ${useCase}` : !nameOk ? "Dataset name: lowercase letters, digits and _" : null;

  async function submit() {
    setBusy(true); setError(null);
    try {
      const r = mode === "new" ? await api.createDataset({ use_case: useCase, name, records: text }) : await api.addRecords(dataset!.name, text, note || undefined);
      onDone(r.name);
    } catch (e) { setError(e); }
    finally { setBusy(false); }
  }

  return (
    <Modal wide title={mode === "new" ? "New dataset" : `Add records to ${dataset?.short_name}`}
           subtitle="An MLflow evaluation dataset in Unity Catalog. Each record: inputs (the prompt variables), expectations (for the rubric and judges), tags.case_id."
           onClose={onClose}
           footer={<>
             {error ? <ErrorNotice error={error} className="mr-auto" compact /> : blocked ? <span className="text-sm text-muted mr-auto">{blocked}</span> : null}
             <button onClick={onClose} className={btn.secondary}>Cancel</button>
             <button onClick={submit} disabled={busy || !!blocked} className={btn.primary}>
               {busy ? <Loader2 size={14} className="animate-spin" /> : <Upload size={14} />} {mode === "new" ? `Create dataset (${preview.ok} records)` : `Add ${preview.ok} records`}
             </button>
           </>}>
      <div className="grid lg:grid-cols-[18rem_minmax(0,1fr)] gap-4">
        <div className="space-y-3 text-sm">
          {mode === "new" ? (
            <>
              <label className="block"><div className="text-xs text-muted mb-1">Use case</div>
                <select value={useCase} onChange={(e) => { setUseCase(e.target.value); setAutoPicked(null); }} className="w-full rounded-lg border border-line bg-bg px-3 py-2 text-sm">
                  {usable.map((u) => <option key={u.name} value={u.name}>{u.name}</option>)}
                </select></label>
              {autoPicked && <div className="text-xs text-ok -mt-2">Picked from the records: their inputs match {autoPicked}'s prompt variables.</div>}
              <label className="block"><div className="text-xs text-muted mb-1">Dataset name</div>
                <input value={name} onChange={(e) => setName(e.target.value.toLowerCase())} className={`w-full rounded-lg border bg-bg px-3 py-2 text-sm font-mono ${taken ? "border-bad" : "border-line"}`} /></label>
              {taken && <div className="text-xs text-bad -mt-2">Already used in {useCase}: names are unique per use case. Add records to the existing dataset or pick another name.</div>}
              {existing.filter((d) => d.use_case === useCase && d.source === "unity_catalog" && !d.golden).length > 0 && (
                <div className="text-[11px] text-muted -mt-1">Existing in {useCase}: {existing.filter((d) => d.use_case === useCase && d.source === "unity_catalog" && !d.golden).map((d) => d.short_name.slice(useCase.length + 1)).join(", ")}</div>)}
              <div className="text-xs text-muted break-all">Created as <span className="font-mono text-ink">{(uc?.prompt_name ?? "").split(".").slice(0, 2).join(".")}.{useCase}_{name}</span></div>
            </>
          ) : (
            <>
              <div className="text-xs text-muted">Records are merged into <span className="font-mono text-ink break-all">{dataset?.name}</span> as a new version.</div>
              <label className="block"><div className="text-xs text-muted mb-1">Change note (optional)</div>
                <input value={note} onChange={(e) => setNote(e.target.value)} placeholder={`Added ${preview.ok || "N"} records`} className="w-full rounded-lg border border-line bg-bg px-3 py-2 text-sm" /></label>
            </>
          )}
          <div className="rounded-lg bg-sunken p-3 text-xs space-y-1">
            <div className="text-muted">Required inputs for {useCase}</div>
            <div className="font-mono">{vars.join(", ") || "–"}</div>
            <div className="text-muted mt-2">Example record (one per line)</div>
            <div className="font-mono break-all">{example}</div>
          </div>
          <label className={`${btn.secondary} cursor-pointer w-full justify-center`}><Upload size={14} /> Upload .jsonl / .json
            <input type="file" accept=".jsonl,.json,application/json" className="hidden" onChange={(e) => onFile(e.target.files?.[0])} /></label>
        </div>
        <div className="min-w-0">
          <div className="text-xs text-muted mb-1">Records (JSONL or a JSON array)</div>
          <textarea value={text} onChange={(e) => setText(e.target.value)} rows={16} spellCheck={false} placeholder={example}
                    className="w-full rounded-lg border border-line bg-bg px-3 py-2 text-xs font-mono outline-none focus:border-accent/60" />
          <div className={`text-xs mt-1 ${preview.problems.length ? "rounded-md bg-bad/10 px-2 py-1" : ""}`}>{preview.problems.length ? <span className="text-bad">{preview.problems.slice(0, 4).join(" · ")}{preview.problems.length > 4 ? ` · +${preview.problems.length - 4} more` : ""}</span>
            : preview.ok ? <span className="text-ok">{preview.ok} records look valid for {useCase}</span> : <span className="text-muted">Paste records or upload a file.</span>}</div>
          {otherFit && mode === "new" && <div className="text-xs mt-1 rounded-md bg-warn/10 text-warn px-2 py-1">These records do not match {useCase} but fit <b>{otherFit}</b>. <button onClick={() => { setUseCase(otherFit!); setAutoPicked(otherFit); }} className="underline">Switch to {otherFit}</button></div>}
          {otherFit && mode === "add" && <div className="text-xs mt-1 rounded-md bg-bad/10 text-bad px-2 py-1">These records belong to {otherFit}, not to this dataset's use case ({useCase}).</div>}
          {softWarnings.map((w) => <div key={w} className="text-xs mt-1 rounded-md bg-warn/10 text-warn px-2 py-1">{w}</div>)}
        </div>
      </div>
    </Modal>
  );
}

function RecordEditor({ record, variables, outputFields = [], onClose, onSave }: { record?: any; variables: string[]; outputFields?: string[]; onClose: () => void; onSave: (r: any) => void }) {
  const [inputs, setInputs] = useState<Record<string, string>>(() => Object.fromEntries(variables.map((v) => [v, record?.inputs?.[v] == null ? "" : typeof record.inputs[v] === "string" ? record.inputs[v] : JSON.stringify(record.inputs[v])])));
  const [expectations, setExpectations] = useState(JSON.stringify(record?.expectations ?? { expected_fields: {}, guidelines: [] }, null, 2));
  const [caseId, setCaseId] = useState(record?.tags?.case_id ?? "");
  let parsed: any = null, parseError = "";
  try { parsed = JSON.parse(expectations); if (typeof parsed !== "object" || Array.isArray(parsed)) parseError = "expectations must be a JSON object"; } catch (e: any) { parseError = e.message; }
  const ok = !parseError && variables.every((v) => inputs[v]?.trim()) && caseId.trim();
  return (
    <Modal title={record?.dataset_record_id ? `Edit record ${record.tags?.case_id ?? ""}` : "Add record"} subtitle="Inputs are the prompt variables; expectations feed the rubric (expected_fields) and the judges (guidelines)."
           onClose={onClose}
           footer={<><button onClick={onClose} className={btn.secondary}>Cancel</button>
             <button disabled={!ok} onClick={() => onSave({ ...(record?.dataset_record_id ? { dataset_record_id: record.dataset_record_id } : {}), inputs, expectations: parsed, tags: { ...(record?.tags ?? {}), case_id: caseId } })} className={btn.primary}>Stage change</button></>}>
      <div className="space-y-3">
        <label className="block"><div className="text-xs text-muted mb-1">case_id</div>
          <input value={caseId} onChange={(e) => setCaseId(e.target.value)} className="w-full rounded-lg border border-line bg-bg px-3 py-2 text-sm font-mono" /></label>
        {variables.map((v) => (
          <label key={v} className="block"><div className="text-xs text-muted mb-1 font-mono">inputs.{v}</div>
            <textarea value={inputs[v] ?? ""} onChange={(e) => setInputs({ ...inputs, [v]: e.target.value })} rows={v.includes("message") || v.includes("narrative") ? 3 : 1}
                      className="w-full rounded-lg border border-line bg-bg px-3 py-2 text-sm" /></label>
        ))}
        <label className="block"><div className="text-xs text-muted mb-1">expectations (JSON)</div>
          <textarea value={expectations} onChange={(e) => setExpectations(e.target.value)} rows={8} spellCheck={false}
                    className="w-full rounded-lg border border-line bg-bg px-3 py-2 text-xs font-mono" /></label>
        {parseError && <div className="text-xs text-bad">{parseError}</div>}
        {!parseError && outputFields.length > 0 && (() => {
          const unknown = Object.keys(parsed?.expected_fields ?? {}).filter((k) => !outputFields.includes(k));
          return unknown.length ? <div className="text-xs rounded-md bg-warn/10 text-warn px-2 py-1">expected_fields {unknown.join(", ")} are not fields of this use case's output ({outputFields.join(", ")}); the rubric will count them as misses.</div> : null;
        })()}
        {variables.some((v) => !inputs[v]?.trim()) && <div className="text-xs text-bad">Every input is required: {variables.filter((v) => !inputs[v]?.trim()).join(", ")}.</div>}
        <div className="text-xs text-muted">Changes are staged; nothing is written until you save them as a new version with a note.</div>
      </div>
    </Modal>
  );
}

function DatasetVersions({ name }: { name: string }) {
  const [versions, setVersions] = useState<DatasetVersion[] | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [picked, setPicked] = useState<string[]>([]);              // version refs: v<n> own snapshot, d<n> Delta
  const [diff, setDiff] = useState<any>(null);
  const [loadingDiff, setLoadingDiff] = useState(false);
  useEffect(() => { api.datasetVersions(name).then((v) => { setVersions(v); setPicked(v.filter((x) => x.ref).slice(0, 2).map((x) => x.ref as string).reverse()); }).catch((e) => setError(e)); }, [name]);
  const byRef = (ref: string) => versions?.find((x) => x.ref === ref);
  const label = (ref: string | number) => { const v = byRef(String(ref)) ?? versions?.find((x) => x.delta_version === ref); return v?.version ? `v${v.version}` : `Delta ${String(ref).replace(/^d/, "")}`; };
  const position = (ref: string) => versions ? versions.length - versions.findIndex((x) => x.ref === ref) : 0;   // older = smaller
  async function compare() {
    const [a, b] = [...picked].sort((x, y) => position(x) - position(y));
    setLoadingDiff(true); setDiff(null);
    try { setDiff(await api.datasetDiff(name, a, b)); } catch (e) { setError(e); }
    finally { setLoadingDiff(false); }
  }
  const toggle = (ref: string) => setPicked((p) => p.includes(ref) ? p.filter((x) => x !== ref) : [...p.slice(-1), ref]);
  const page = usePagination(versions ?? [], [name]);
  if (error) return <ErrorNotice error={error} />;
  if (!versions) return <div className="text-sm text-muted"><Loader2 size={14} className="inline animate-spin mr-2" />Loading versions…</div>;
  return (
    <div className="space-y-3">
      <Card className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead className="text-xs text-muted"><tr>{["", "Version", "Change note", "By", "When", "Changes", "Records", "Digest"].map((h) => <th key={h} className="text-left font-medium px-3 py-2 whitespace-nowrap">{h}</th>)}</tr></thead>
          <tbody>
            {page.visible.map((v) => (
              <tr key={v.ref ?? `${v.version}-${v.delta_version}`} className="border-t border-line">
                <td className="px-3 py-2">{v.ref ? <input type="checkbox" checked={picked.includes(v.ref)} onChange={() => toggle(v.ref as string)} /> : <span title="No snapshot and no time travel on this platform" className="text-muted">–</span>}</td>
                <td className="px-3 py-2 whitespace-nowrap">{v.version ? <span className="font-medium">v{v.version}</span> : <Badge tone="warn">outside the app</Badge>}
                  <div className="text-[11px] text-muted">{v.snapshot ? "own snapshot" : v.delta_version != null ? `Delta ${v.delta_version}` : "no snapshot"}</div></td>
                <td className="px-3 py-2">{v.note}</td>
                <td className="px-3 py-2 text-muted text-xs">{v.by ?? "–"}</td>
                <td className="px-3 py-2 text-muted text-xs whitespace-nowrap">{fmt.when(v.at)}</td>
                <td className="px-3 py-2 whitespace-nowrap">{v.source === "app" ? <span className="text-xs"><span className="text-ok">+{v.added ?? 0}</span> <span className="text-accent">~{v.updated ?? 0}</span> <span className="text-bad">−{v.removed ?? 0}</span></span> : "–"}</td>
                <td className="px-3 py-2">{v.records ?? "–"}</td>
                <td className="px-3 py-2 font-mono text-xs text-muted">{v.digest ?? "–"}</td>
              </tr>
            ))}
            {versions.length === 0 && <tr><td colSpan={8}><Empty>No versions yet.</Empty></td></tr>}
          </tbody>
        </table>
        {page.control}
      </Card>
      <div className="flex items-center gap-2 text-sm">
        <button onClick={compare} disabled={picked.length !== 2 || loadingDiff} className={btn.secondary}>{loadingDiff ? <Loader2 size={14} className="animate-spin" /> : <GitCompare size={14} />} Compare {picked.length === 2 ? [...picked].sort((x, y) => position(x) - position(y)).map(label).join(" → ") : "(pick two)"}</button>
        <span className="text-xs text-muted">Evaluation runs record the dataset digest, so each run's evidence maps to one version.</span>
      </div>
      {diff && (
        <div className="space-y-3">
          <div className="text-sm">{label(diff.from_ref ?? diff.from)} → {label(diff.to_ref ?? diff.to)}: <span className="text-ok">+{diff.added.length} added</span> · <span className="text-accent">~{diff.changed.length} changed</span> · <span className="text-bad">−{diff.removed.length} removed</span> · {diff.unchanged} unchanged</div>
          {diff.changed.map((c: any) => (
            <Card key={c.key} className="overflow-hidden">
              <div className="px-3 py-2 text-sm font-medium border-b border-line">~ {c.key}</div>
              <div className="grid grid-cols-2 divide-x divide-line">
                <div className="p-3 bg-bad/5"><div className="text-xs text-muted mb-1">{label(diff.from_ref ?? diff.from)}</div><JsonView value={c.before} className="max-h-72" /></div>
                <div className="p-3 bg-ok/5"><div className="text-xs text-muted mb-1">{label(diff.to_ref ?? diff.to)}</div><JsonView value={c.after} className="max-h-72" /></div>
              </div>
            </Card>
          ))}
          {diff.added.map((r: any) => <Card key={`a-${r.key}`} className="p-3 border-ok/40 bg-ok/5"><div className="text-sm font-medium mb-1 text-ok">+ {r.key}</div><JsonView value={{ inputs: r.inputs, expectations: r.expectations }} className="max-h-60" /></Card>)}
          {diff.removed.map((r: any) => <Card key={`r-${r.key}`} className="p-3 border-bad/40 bg-bad/5"><div className="text-sm font-medium mb-1 text-bad">− {r.key}</div><JsonView value={{ inputs: r.inputs, expectations: r.expectations }} className="max-h-60" /></Card>)}
          {!diff.added.length && !diff.removed.length && !diff.changed.length && <Empty>No differences.</Empty>}
        </div>
      )}
    </div>
  );
}

// All datasets as one table: search, filter by use case and kind, sort by recent change. Scales to
// many use cases and datasets; a row opens the dataset full width.
function DatasetList({ datasets, useCases, error, onOpen, onNew }: {
  datasets: DatasetInfo[] | null; useCases: UseCase[]; error: unknown; onOpen: (name: string) => void; onNew: () => void;
}) {
  const [q, setQ] = useState("");
  const [cases, setCases] = useState<string[]>([]);
  const [kinds, setKinds] = useState<string[]>([]);
  const [sort, setSort] = useState<"use_case" | "updated">("use_case");
  const kind = (d: DatasetInfo) => d.source === "golden_set" ? "Seed file" : d.golden ? "Golden set" : "Dataset";
  const label = (d: DatasetInfo) => d.source === "golden_set" ? "golden set seed file" : d.golden ? "golden set" : d.short_name.slice(d.use_case.length + 1);
  const rows = (datasets ?? [])
    .filter((d) => (!cases.length || cases.includes(d.use_case)) && (!kinds.length || kinds.includes(kind(d))))
    .filter((d) => !q || `${d.name} ${d.use_case} ${kind(d)}`.toLowerCase().includes(q.toLowerCase()))
    .sort((a, b) => sort === "updated" ? String(b.updated ?? "").localeCompare(String(a.updated ?? "")) : `${a.use_case}${a.source}${a.short_name}`.localeCompare(`${b.use_case}${b.source}${b.short_name}`));
  const useCaseNames = Array.from(new Set([...(datasets ?? []).map((d) => d.use_case), ...useCases.filter((u) => !u.error).map((u) => u.name)])).sort();
  const page = usePagination(rows, [q, cases, kinds, sort]);
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <div className="relative"><Search size={14} className="absolute left-2.5 top-2.5 text-muted" />
          <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search datasets" className="rounded-lg border border-line bg-bg pl-8 pr-3 py-1.5 text-sm w-64" /></div>
        <MultiSelect label="Use case" options={useCaseNames} value={cases} onChange={setCases} />
        <MultiSelect label="Kind" options={["Golden set", "Dataset", "Seed file"]} value={kinds} onChange={setKinds} />
        <select value={sort} onChange={(e) => setSort(e.target.value as any)} className="rounded-lg border border-line bg-bg px-2 py-1.5 text-sm">
          <option value="use_case">Sort: use case</option><option value="updated">Sort: last changed</option>
        </select>
        <div className="flex-1" />
        <button onClick={onNew} className={btn.primary}><Plus size={14} /> New dataset</button>
      </div>
      <ErrorNotice error={error} />
      <Card className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead className="text-xs text-muted"><tr>{["Dataset", "Use case", "Kind", "Records", "Version", "Last change", ""].map((h) => <th key={h} className="text-left font-medium px-3 py-2 whitespace-nowrap">{h}</th>)}</tr></thead>
          <tbody>
            {datasets == null && <tr><td colSpan={7} className="px-3 py-3 text-muted"><Loader2 size={14} className="inline animate-spin mr-2" />Loading datasets…</td></tr>}
            {page.visible.map((d) => (
              <tr key={d.name} onClick={() => onOpen(d.name)} className="border-t border-line cursor-pointer hover:bg-sunken">
                <td className="px-3 py-2"><div className="flex items-center gap-2 font-medium"><Database size={13} className="text-muted" />{label(d)}</div>
                  <div className="text-[11px] text-muted font-mono truncate max-w-xs">{d.source === "golden_set" ? d.path : d.name}</div></td>
                <td className="px-3 py-2 whitespace-nowrap">{d.use_case}</td>
                <td className="px-3 py-2"><Badge tone={d.golden && d.adopted ? "accent" : d.source === "golden_set" || d.golden ? "warn" : "ok"}>{kind(d)}{d.source === "golden_set" || (d.golden && !d.adopted) ? " · not adopted" : d.golden ? " · owned" : ""}</Badge></td>
                <td className="px-3 py-2">{d.records ?? "–"}</td>
                <td className="px-3 py-2 whitespace-nowrap">{d.source === "golden_set" ? "seed" : d.version ?? (d.golden ? "not adopted" : "–")}</td>
                <td className="px-3 py-2 text-xs text-muted whitespace-nowrap">{d.source === "golden_set" ? "–" : `${fmt.when(d.updated)}${d.changed_by ? ` · ${d.changed_by}` : ""}`}</td>
                <td className="px-3 py-2 text-xs text-accent whitespace-nowrap">Open →</td>
              </tr>
            ))}
            {datasets && rows.length === 0 && <tr><td colSpan={7}><Empty>No datasets match. {cases.length || kinds.length || q ? "Clear the filters, or " : ""}create one with New dataset.</Empty></td></tr>}
          </tbody>
        </table>
        {page.control}
      </Card>
      <div className="text-xs text-muted">{rows.length} of {datasets?.length ?? 0} datasets · names are unique per use case · each use case has one golden set: adopt it once, then you own and version it here (seed files disappear after adoption).</div>
    </div>
  );
}
