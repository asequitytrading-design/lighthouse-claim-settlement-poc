import { ReactNode, useEffect, useMemo, useState } from "react";
import { useAccess } from "./Access";
import { ArrowLeft, CheckCircle2, ExternalLink, FilePlus2, FlaskConical, GitCompare, Loader2, Plus, Rocket, ShieldCheck, Wand2, XCircle } from "lucide-react";
import { api, errorText, fmt, PromptSummary, PromptUseCase, PromptVersion } from "../api";
import Page, { Card } from "./Page";
import { ErrorNotice, Badge, btn, CodeBlock, Empty, JsonView, KeyValues, Modal, statusTone, Tabs, usePagination, verdictTone } from "./ui";
import { JobCard, useJobs } from "./EvalJobs";

type Tab = "template" | "compare" | "evals" | "review" | "details";
const STATUS_FILTERS = ["all", "published", "approved", "pending review", "rejected"] as const;

// MLflow-style Prompt Registry with the Lighthouse review gate: evaluate -> review -> approve -> publish.
export default function PromptRegistry({ route, onRoute, onOpenRun, onTest }: {
  route: string[]; onRoute: (parts: string[]) => void; onOpenRun: (runId: string) => void; onTest: (name: string, version: string) => void;
}) {
  const [name, versionParam, runParam] = route;
  return name ? <PromptDetail name={decodeURIComponent(name)} version={versionParam} runId={runParam}
                              onBack={() => onRoute([])} onRoute={onRoute} onOpenRun={onOpenRun} onTest={onTest} />
              : <PromptList onOpen={(n, v) => onRoute([encodeURIComponent(n), ...(v ? [v] : [])])} />;
}

function PromptList({ onOpen }: { onOpen: (name: string, version?: string) => void }) {
  const [prompts, setPrompts] = useState<PromptSummary[] | null>(null);
  const [creating, setCreating] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [filter, setFilter] = useState("");
  // A prompt the app cannot read comes back as {name, short_name, error} without version lists: default them.
  useEffect(() => { api.prompts().then((ps) => setPrompts(ps.map((p) => ({ ...p, approved_versions: p.approved_versions ?? [], pending_versions: p.pending_versions ?? [] })))).catch((e) => { setPrompts([]); setError(e); }); }, []);
  const shown = (prompts ?? []).filter((p) => !filter || p.name.toLowerCase().includes(filter.toLowerCase()));
  const page = usePagination(shown, [filter]);
  const approved = (prompts ?? []).flatMap((p) => p.approved_versions.map((v) => ({ p, v })));
  const { can } = useAccess();

  return (
    <Page title="Prompt Registry" subtitle="Prompts in the Unity Catalog prompt registry (MLflow). A version is published only after an evidence-bound human approval; the copilot, try and the Playground load the published version (@champion)."
          actions={can("prompt.create") ? <button onClick={() => setCreating(true)} className={btn.primary}><Plus size={14} /> Create prompt</button> : undefined}>
      {creating && <NewPromptDialog onClose={() => setCreating(false)} onCreated={(n, v) => { setCreating(false); onOpen(n, v); }} />}
      <ErrorNotice error={error} className="mb-4" />
      <div className="grid md:grid-cols-3 gap-4 mb-4">
        {[["Prompts", prompts?.length], ["Approved versions", approved.length],
          ["Awaiting review", (prompts ?? []).reduce((a, p) => a + p.pending_versions.length, 0)]].map(([l, v]) => (
          <Card key={String(l)} className="p-4"><div className="text-xs text-muted">{l}</div><div className="text-2xl font-semibold mt-1">{prompts ? v : "…"}</div></Card>
        ))}
      </div>
      <Card className="overflow-hidden">
        <div className="px-4 py-3 border-b border-line flex items-center justify-between gap-3">
          <div className="text-sm font-medium">Prompts</div>
          <input value={filter} onChange={(e) => setFilter(e.target.value)} placeholder="Search prompts"
                 className="rounded-lg border border-line bg-bg px-3 py-1.5 text-sm outline-none focus:border-accent/60 w-64" />
        </div>
        <div className="overflow-x-auto scrollbar-thin"><table className="w-full text-sm">
          <thead className="text-xs text-muted"><tr>{["Name", "Latest version", "Published (@champion)", "Approved versions", "Awaiting review", "Last updated"].map((h) => <th key={h} className="text-left font-medium px-4 py-2">{h}</th>)}</tr></thead>
          <tbody>
            {prompts == null && <tr><td colSpan={6} className="px-4 py-3 text-muted"><Loader2 size={14} className="inline animate-spin mr-2" />Loading registry…</td></tr>}
            {page.visible.map((p) => (
              <tr key={p.name} onClick={() => onOpen(p.name)} className="border-t border-line cursor-pointer hover:bg-sunken">
                <td className="px-4 py-2.5"><div className="font-medium text-accent">{p.short_name}</div><div className="text-xs text-muted">{p.name}</div>{p.error && <div className="text-xs text-bad mt-0.5">{p.error}</div>}</td>
                <td className="px-4 py-2.5">{p.latest_version ? `v${p.latest_version}` : "–"}</td>
                <td className="px-4 py-2.5">{p.published_version ? <Badge tone="accent">v{p.published_version}</Badge> : <span className="text-muted text-xs">not published</span>}</td>
                <td className="px-4 py-2.5"><div className="flex gap-1 flex-wrap">{p.approved_versions.length ? p.approved_versions.map((v) => <Badge key={v} tone="ok">v{v}</Badge>) : <span className="text-muted text-xs">none</span>}</div></td>
                <td className="px-4 py-2.5"><div className="flex gap-1 flex-wrap">{p.pending_versions.map((v) => <Badge key={v} tone="warn">v{v}</Badge>)}</div></td>
                <td className="px-4 py-2.5 text-muted">{fmt.when(p.updated_ms)}</td>
              </tr>
            ))}
            {prompts && shown.length === 0 && <tr><td colSpan={6}><Empty>No prompts found.</Empty></td></tr>}
          </tbody>
        </table></div>
        {page.control}
      </Card>
    </Page>
  );
}

function PromptDetail({ name, version, runId, onBack, onRoute, onOpenRun, onTest }: {
  name: string; version?: string; runId?: string; onBack: () => void; onRoute: (p: string[]) => void; onOpenRun: (id: string) => void;
  onTest: (name: string, version: string) => void;
}) {
  const [data, setData] = useState<{ versions: PromptVersion[]; eval_runs: any[] } | null>(null);
  const { can, canOwn } = useAccess();
  const [error, setError] = useState<unknown>(null);
  const [status, setStatus] = useState<(typeof STATUS_FILTERS)[number]>("all");
  const [tab, setTab] = useState<Tab>(runId ? "review" : "template");
  const [compareWith, setCompareWith] = useState<string>("");
  const [editing, setEditing] = useState<string | null>(null);      // base version of the New version editor
  const { jobs, openDialog } = useJobs();

  const load = () => api.promptVersions(name).then(setData).catch((e) => setError(e));
  useEffect(() => { load(); }, [name]);
  const promptJobs = jobs.filter((j) => j.prompt_name === name);
  const doneCount = promptJobs.filter((j) => j.done).length;
  useEffect(() => { if (doneCount) load(); }, [doneCount]);        // a run finished: show it
  const versions = data?.versions ?? [];
  const selected = versions.find((v) => v.version === version) ?? versions[0];
  const select = (v: string, run?: string) => onRoute([encodeURIComponent(name), v, ...(run ? [run] : [])]);
  const runs = (data?.eval_runs ?? []).filter((r) => selected && String(r.prompt_version) === selected.version);
  const listed = versions.filter((v) => status === "all" || v.status === status);
  const versionPage = usePagination(listed, [status, name]);
  useEffect(() => {
    if (selected && !compareWith) setCompareWith(versions.find((v) => v.version !== selected.version)?.version ?? "");
  }, [selected?.version, versions.length]);
  const runEval = (v: string, note?: string) => openDialog({ promptName: name, version: v, versions: versions.map((x) => x.version), note });
  const versionJobs = promptJobs.filter((j) => selected && j.version === selected.version);

  return (
    <Page title={name.split(".").pop() ?? name} subtitle={name}
          actions={<div className="flex items-center gap-2">
            <button onClick={onBack} className={`${btn.back} mr-2`}><ArrowLeft size={15} /> All prompts</button>
            {selected && can("playground.run") && <button onClick={() => onTest(name, selected.version)} className={btn.secondary} title="Try this version on a model before evaluating it"><Wand2 size={14} /> Test in Playground</button>}
            {selected && can("eval.run") && <button onClick={() => runEval(selected.version)} className={btn.secondary}><FlaskConical size={14} /> Run evaluation</button>}
            {selected && canOwn("prompt.edit") && <button onClick={() => setEditing(selected.version)} className={btn.primary}><FilePlus2 size={14} /> New version</button>}
          </div>}>
      {editing && selected && <NewVersionDialog name={name} versions={versions} base={editing} onClose={() => setEditing(null)}
                                                onRegistered={(v, next) => { setEditing(null); load().then(() => { select(v); setTab("template");
                                                  if (next === "evaluate") runEval(v, `Version ${v} registered. Run its evaluation to create evidence for review.`);
                                                  if (next === "test") onTest(name, v); }); }} />}
      <ErrorNotice error={error} className="mb-4" />
      {!data && !error && <div className="text-sm text-muted"><Loader2 size={14} className="inline animate-spin mr-2" />Loading versions…</div>}
      {data && (
        <div className="grid md:grid-cols-[13rem_minmax(0,1fr)] xl:grid-cols-[16rem_minmax(0,1fr)] gap-4">
          <Card className="overflow-hidden self-start">
            <div className="px-3 py-2 border-b border-line flex flex-wrap gap-1">
              {STATUS_FILTERS.map((s) => (
                <button key={s} onClick={() => setStatus(s)} className={`text-[11px] px-2 py-0.5 rounded-full border ${status === s ? "border-accent text-accent bg-accent/10" : "border-line text-muted hover:text-ink"}`}>{s}</button>
              ))}
            </div>
            {versionPage.visible.map((v) => (
              <button key={v.version} onClick={() => select(v.version)}
                      className={`w-full text-left px-3 py-2.5 border-t border-line first:border-0 hover:bg-sunken ${selected?.version === v.version ? "bg-sunken" : ""}`}>
                <div className="flex items-center justify-between gap-2">
                  <span className="font-medium">Version {v.version}</span>
                  <Badge tone={statusTone(v.status)}>{v.status}</Badge>
                </div>
                <div className="text-xs text-muted mt-0.5 truncate">{v.commit_message ?? "–"}</div>
                <div className="text-[11px] text-muted mt-0.5 flex gap-1.5">{fmt.when(v.created_ms)}{v.latest && <span>· latest</span>}{v.aliases.map((a) => <span key={a} className="text-accent">@{a}</span>)}</div>
              </button>
            ))}
            {listed.length === 0 && <Empty>No {status} versions.</Empty>}
            {listed.length > 0 && <div className="[&_[data-testid=pagination]]:justify-center [&_label]:hidden">{versionPage.control}</div>}
          </Card>
          {selected && (
            <div className="min-w-0">
              <Lifecycle version={selected} runs={runs} />
              <NextStep version={selected} runs={runs} jobs={versionJobs} onTest={() => onTest(name, selected.version)}
                        onRunEval={() => runEval(selected.version)} onNewVersion={() => setEditing(selected.version)}
                        onReview={(id) => { select(selected.version, id); setTab("review"); }}
                        onOpenRun={onOpenRun} onPublishTab={() => setTab("review")} />
              <Tabs value={tab} onChange={setTab} tabs={[
                { id: "template", label: "Template" }, { id: "compare", label: <span className="inline-flex items-center gap-1"><GitCompare size={13} /> Compare</span> },
                { id: "evals", label: `Evaluations (${runs.length})` }, { id: "review", label: "Review & Publish" }, { id: "details", label: "Details" }]} />
              {tab === "template" && (
                <Card className="p-4">
                  <div className="flex flex-wrap gap-2 text-xs text-muted mb-3">
                    <span>{selected.is_chat ? "chat template" : "text template"}</span>
                    <span>· {selected.template.length} characters</span>
                    <span>· variables: {selected.variables.length ? selected.variables.map((v) => `{{${v}}}`).join(", ") : "none"}</span>
                  </div>
                  <JsonView value={selected.template} className="max-h-[32rem] text-[13px] leading-6" />
                </Card>
              )}
              {tab === "compare" && (
                <Card className="p-4">
                  <div className="flex flex-wrap items-center gap-2 text-sm mb-3">
                    <span className="text-muted">Compare</span>
                    <select value={compareWith} onChange={(e) => setCompareWith(e.target.value)} className="rounded-lg border border-line bg-bg px-2 py-1 text-sm">
                      {versions.filter((v) => v.version !== selected.version).map((v) => <option key={v.version} value={v.version}>version {v.version} ({v.status})</option>)}
                    </select>
                    <span className="text-muted">with version {selected.version}</span>
                  </div>
                  {compareWith ? (() => {
                    const other = versions.find((v) => v.version === compareWith);
                    const older = Number(compareWith) < Number(selected.version);   // older on the left
                    return <Diff left={{ version: older ? other : selected }} right={{ version: older ? selected : other }} />;
                  })() : <Empty>Only one version.</Empty>}
                </Card>
              )}
              {tab === "evals" && (
                <div className="space-y-3">
                  {versionJobs.filter((j) => !j.done).map((j) => <JobCard key={j.job_id} job={j} />)}
                  <RunsTable runs={runs} onOpenRun={onOpenRun} onReview={(id) => { select(selected.version, id); setTab("review"); }} onRunEval={() => runEval(selected.version)} />
                </div>
              )}
              {tab === "review" && <Review name={name} version={selected} runs={runs} runId={runId}
                                           onDone={() => load()} onPickRun={(id) => select(selected.version, id)} onOpenRun={onOpenRun} onRunEval={() => runEval(selected.version)} />}
              {tab === "details" && (
                <Card className="p-4 space-y-4">
                  <KeyValues rows={[["Name", name], ["Version", selected.version], ["Status", <Badge tone={statusTone(selected.status)}>{selected.status}</Badge>],
                    ["Aliases", selected.aliases.map((a) => `@${a}`).join(" ") || "–"], ["Created (UTC)", fmt.when(selected.created_ms)],
                    ["Commit message", selected.commit_message]]} />
                  <div>
                    <div className="text-xs text-muted mb-1">Review record (prompt version tags)</div>
                    {selected.review ? <JsonView value={selected.review} /> : <div className="text-sm text-muted">No decision recorded yet.</div>}
                  </div>
                  {Object.keys(selected.tags).length > 0 && <div><div className="text-xs text-muted mb-1">Tags</div><JsonView value={selected.tags} /></div>}
                </Card>
              )}
            </div>
          )}
        </div>
      )}
    </Page>
  );
}

function Lifecycle({ version, runs }: { version: PromptVersion; runs: any[] }) {
  const ready = runs.some((r) => String(r.verdict).startsWith("READY"));
  const decided = version.review?.decision;
  const steps: [string, boolean, string][] = [
    ["Registered", true, `version ${version.version}`],
    ["Evaluated", runs.length > 0, runs.length ? `${runs.length} run${runs.length > 1 ? "s" : ""}${ready ? ", ready for review" : ""}` : "no eval run yet"],
    ["Reviewed", !!decided, decided ? `${decided} by ${version.review?.reviewer}` : "awaiting a human reviewer"],
    ["Published", version.status === "published", version.status === "published" ? "@champion" : decided === "approved" ? "approved, not published" : "–"],
  ];
  return (
    <div className="grid grid-cols-2 lg:grid-cols-4 gap-2 mb-4">
      {steps.map(([label, done, detail], i) => (
        <div key={label} className={`rounded-lg border px-3 py-2 ${done ? (label === "Reviewed" && decided === "rejected" ? "border-bad/40 bg-bad/5" : "border-ok/40 bg-ok/5") : "border-line"}`}>
          <div className="text-xs text-muted">{i + 1}. {label}</div>
          <div className="text-sm truncate" title={detail}>{detail}</div>
        </div>
      ))}
    </div>
  );
}

function RunsTable({ runs, onOpenRun, onReview, onRunEval }: { runs: any[]; onOpenRun: (id: string) => void; onReview: (id: string) => void; onRunEval: () => void }) {
  const page = usePagination(runs, [runs.length]);
  if (!runs.length) return (
    <Card className="p-6 text-center">
      <div className="text-sm text-muted mb-3">No evaluation has run on this version yet. Runs of unregistered drafts (<code>draft-…</code>) are listed under Evaluations but cannot count for a version.</div>
      <button onClick={onRunEval} className={btn.primary}><FlaskConical size={14} /> Run evaluation</button>
    </Card>
  );
  // Responsive: Judge/Dataset hide on narrower widths, the table scrolls if still too wide, and the
  // actions column stays pinned on the right so it is never clipped.
  const th = "text-left font-medium px-3 py-2 whitespace-nowrap";
  return (
    <Card className="overflow-hidden">
      <div className="overflow-x-auto scrollbar-thin">
        <table className="w-full text-sm">
          <thead className="text-xs text-muted"><tr>
            <th className={th}>Finished</th><th className={th}>Model</th>
            <th className={`${th} hidden xl:table-cell`}>Judge</th><th className={`${th} hidden 2xl:table-cell`}>Dataset</th>
            <th className={th}>Cases</th><th className={th}>Combined</th><th className={th}>Verdict</th><th className={th}>Review</th>
            <th className={`${th} sticky right-0 bg-panel shadow-[-8px_0_8px_-8px_rgba(0,0,0,0.15)]`}><span className="sr-only">Actions</span></th>
          </tr></thead>
          <tbody>{page.visible.map((r) => (
            <tr key={r.run_id} className="group border-t border-line hover:bg-sunken">
              <td className="px-3 py-2 text-muted whitespace-nowrap">{fmt.when(r.finished_at)}</td>
              <td className="px-3 py-2 whitespace-nowrap">{r.model_key}</td>
              <td className="px-3 py-2 text-muted whitespace-nowrap hidden xl:table-cell">{r.judge_model_key ?? "–"}</td>
              <td className="px-3 py-2 text-muted whitespace-nowrap hidden 2xl:table-cell">{r.dataset_version ?? "–"}</td>
              <td className="px-3 py-2">{r.cases}</td>
              <td className="px-3 py-2 whitespace-nowrap">{fmt.pct(r.combined_score)}</td>
              <td className="px-3 py-2"><Badge tone={verdictTone(r.verdict)}>{r.verdict}</Badge></td>
              <td className="px-3 py-2">{r.review ? <Badge tone={r.review.decision === "approved" ? "ok" : "bad"}>{r.review.decision}</Badge> : <span className="text-xs text-muted">–</span>}</td>
              <td className="px-3 py-2 whitespace-nowrap text-xs sticky right-0 bg-panel group-hover:bg-sunken shadow-[-8px_0_8px_-8px_rgba(0,0,0,0.15)]">
                <button onClick={() => onOpenRun(r.run_id)} className="text-accent mr-3 hover:underline">Open run</button>
                <button onClick={() => onReview(r.run_id)} className="text-accent hover:underline">Review</button>
              </td>
            </tr>))}
          </tbody>
        </table>
      </div>
      {page.control}
    </Card>
  );
}

function Review({ name, version, runs, runId, onDone, onPickRun, onOpenRun, onRunEval }: {
  name: string; version: PromptVersion; runs: any[]; runId?: string; onDone: () => void; onPickRun: (id: string) => void; onOpenRun: (id: string) => void; onRunEval: () => void;
}) {
  const [decision, setDecision] = useState<"approved" | "rejected">("approved");
  const { canOwn, me } = useAccess();   // the API enforces the same rules (separation of duties, AC8/AC13)
  const author = version.tags?.lighthouse_author_principal;
  const mine = !!author && author === me?.principal?.principal_id;
  const selfBlocked = mine && me?.active_org?.self_approval === "blocked";   // the org wants another approver
  const selfApproved = version.review?.self_approved === "true";
  const [check, setCheck] = useState<any>(null);
  const [checking, setChecking] = useState(false);
  const [reviewer, setReviewer] = useState(() => { try { return localStorage.getItem("lh-reviewer") ?? ""; } catch { return ""; } });
  const [rationale, setRationale] = useState("");
  const [publish, setPublish] = useState(true);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<{ tone: string; text: string } | null>(null);
  const run = useMemo(() => runs.find((r) => r.run_id === runId) ?? null, [runs, runId]);

  useEffect(() => {
    setCheck(null); setMessage(null);
    if (!runId) return;
    setChecking(true);
    api.review(name, version.version, runId, decision).then(setCheck).catch((e) => setMessage({ tone: "bad", text: errorText(e) })).finally(() => setChecking(false));
  }, [runId, decision, version.version]);

  async function submit() {
    setBusy(true); setMessage(null);
    try { localStorage.setItem("lh-reviewer", reviewer); } catch { /* ignore */ }
    try {
      const r = await api.decide(name, version.version, { run_id: runId!, decision, reviewer, rationale, publish: decision === "approved" && publish });
      setMessage({ tone: "ok", text: `Recorded ${r.decision} ${r.record_id.slice(0, 8)} by ${r.reviewer}${r.published ? ` and published: @champion → v${version.version}${r.previous_version ? ` (was v${r.previous_version})` : ""}` : ""}.` });
      setRationale(""); onDone();
    } catch (e) { setMessage({ tone: "bad", text: errorText(e) }); }
    finally { setBusy(false); }
  }

  async function doPublish() {
    setBusy(true); setMessage(null);
    try {
      const r = await api.publish(name, version.version);
      setMessage({ tone: "ok", text: `Published: @champion → v${r.version}${r.previous_version ? ` (was v${r.previous_version})` : ""}. The copilot, try and the Playground now load this version.` });
      onDone();
    } catch (e) { setMessage({ tone: "bad", text: errorText(e) }); }
    finally { setBusy(false); }
  }

  const allowed = check?.allowed && reviewer.trim() && rationale.trim().length >= 20;
  return (
    <div className="space-y-4">
      {version.status === "approved" && (
        <Card className="p-4 flex items-center justify-between gap-4">
          <div className="text-sm"><div className="font-medium flex items-center gap-2">Approved, not published{selfApproved && <Badge tone="warn">Self-approved</Badge>}</div>
            <div className="text-muted">Approved by {version.review?.reviewer} on {version.review?.decided_at} (run {version.review?.run_id?.slice(0, 8)}). Publishing moves @champion to this version.</div></div>
          {!selfBlocked && canOwn("prompt.version.publish") && <button onClick={doPublish} disabled={busy} className={btn.primary}><Rocket size={14} /> Publish v{version.version}</button>}
        </Card>
      )}
      {version.status === "published" && (
        <Card className="p-4 text-sm"><span className="font-medium">Published.</span>{selfApproved && <> <Badge tone="warn">Self-approved</Badge></>} <span className="text-muted">@champion → v{version.version}, approved by {version.review?.reviewer} on {version.review?.decided_at}. A new decision on another run is still recorded.</span></Card>
      )}
      <Card className="p-4">
        <div className="text-sm font-medium mb-1">1. Choose the evaluation run that is the evidence</div>
        <div className="text-xs text-muted mb-3">The decision is bound to this run: same prompt version, finished, verdict READY FOR HUMAN REVIEW, every hard gate passing, scored with the current evaluation spec.</div>
        {runs.length === 0 ? <div className="text-sm text-muted flex items-center gap-3 flex-wrap">No evaluation run for version {version.version} yet. <button onClick={onRunEval} className={btn.secondary}><FlaskConical size={14} /> Run evaluation</button><span className="text-xs">It appears here when it finishes.</span></div> : (
          <div className="flex flex-wrap gap-2">
            {runs.map((r) => (
              <button key={r.run_id} onClick={() => onPickRun(r.run_id)}
                      className={`text-left rounded-lg border px-3 py-2 text-xs ${runId === r.run_id ? "border-accent bg-accent/5" : "border-line hover:bg-sunken"}`}>
                <div className="flex items-center gap-2"><span className="font-mono">{r.run_id.slice(0, 8)}</span><Badge tone={verdictTone(r.verdict)}>{r.verdict}</Badge></div>
                <div className="text-muted mt-0.5">{r.model_key} · {r.cases} cases · {fmt.pct(r.combined_score)} · {fmt.when(r.finished_at)}</div>
              </button>
            ))}
          </div>
        )}
      </Card>
      {runId && (
        <Card className="p-4">
          <div className="flex items-center justify-between mb-3">
            <div className="text-sm font-medium">2. Evidence checks</div>
            <div className="flex items-center gap-3 text-xs">
              <button onClick={() => onOpenRun(runId)} className={btn.link}>Open run in Evaluations</button>
              {run?.mlflow_url && <a href={run.mlflow_url} target="_blank" rel="noreferrer" className="text-accent inline-flex items-center gap-1">MLflow <ExternalLink size={12} /></a>}
            </div>
          </div>
          <div className="flex gap-2 mb-3">
            {(["approved", "rejected"] as const).filter((d) => d === "approved" ? canOwn("prompt.version.approve") && !selfBlocked : canOwn("prompt.version.reject")).map((d) => (
              <button key={d} onClick={() => setDecision(d)} className={`text-sm rounded-lg border px-3 py-1.5 ${decision === d ? (d === "approved" ? "border-ok bg-ok/10 text-ok" : "border-bad bg-bad/10 text-bad") : "border-line hover:bg-sunken"}`}>{d === "approved" ? "Approve" : "Reject"}</button>
            ))}
          </div>
          {selfBlocked && <div className="text-sm text-muted mb-3">You registered this version, and {me?.active_org?.name ?? "this organization"} asks for another person to approve it. A developer, reviewer or org admin of the organization can approve it; you can still reject it.</div>}
          {mine && !selfBlocked && canOwn("prompt.version.approve") && <div className="text-sm text-muted mb-3">You registered this version. If you approve it, the decision is recorded as self-approved.</div>}
          {checking && <div className="text-sm text-muted"><Loader2 size={14} className="inline animate-spin mr-2" />Checking evidence…</div>}
          {check && (
            <>
              <ul className="space-y-1.5 text-sm">
                {check.checks.map((c: any) => (
                  <li key={c.name} className="flex items-start gap-2">
                    {c.passed ? <CheckCircle2 size={16} className="text-ok mt-0.5 shrink-0" /> : <XCircle size={16} className="text-bad mt-0.5 shrink-0" />}
                    <span className="font-mono text-xs mt-0.5 w-40 shrink-0">{c.name}</span><span className="text-muted">{c.detail}</span>
                  </li>
                ))}
              </ul>
              <div className="mt-3 text-xs text-muted">Evidence: model {check.evidence.model_service} · judge {check.evidence.judge_model} · dataset {check.evidence.dataset} {check.evidence.dataset_version} · combined {fmt.pct(check.evidence.combined_score)} · hard gates {fmt.pct(check.evidence.hard_gate_pass_rate)} · @champion now {check.current_champion ? `v${check.current_champion}` : "unset"}
                {check.evidence.eval_config && <div>Configuration {check.evidence.eval_config}: the always-on rules and {check.evidence.scorers} · pass from {fmt.pct(Number(check.evidence.pass_threshold))}</div>}</div>
              {!check.allowed && <div className="mt-3 text-sm rounded-lg bg-bad/10 text-bad px-3 py-2">The evidence does not support {decision === "approved" ? "an approval" : "this decision"}. Nothing can be recorded on this run.</div>}
            </>
          )}
        </Card>
      )}
      {runId && check?.allowed && (
        <Card className="p-4">
          <div className="text-sm font-medium mb-3">3. Record the decision</div>
          <div className="grid md:grid-cols-2 gap-3">
            <label className="block"><div className="text-xs text-muted mb-1">Reviewer (name and role)</div>
              <input value={reviewer} onChange={(e) => setReviewer(e.target.value)} placeholder="e.g. A. Reviewer, operations lead"
                     className="w-full rounded-lg border border-line bg-bg px-3 py-2 text-sm outline-none focus:border-accent/60" /></label>
            {decision === "approved" && (
              <label className="flex items-center gap-2 text-sm mt-5">
                <input type="checkbox" checked={publish} onChange={(e) => setPublish(e.target.checked)} />
                Publish now (move @champion to v{version.version})
              </label>
            )}
          </div>
          <label className="block mt-3"><div className="text-xs text-muted mb-1">Rationale (at least 20 characters; stored with the record)</div>
            <textarea value={rationale} onChange={(e) => setRationale(e.target.value)} rows={3}
                      placeholder="What you checked: gate results, judge rationales on the evidence traces, differences from the published version…"
                      className="w-full rounded-lg border border-line bg-bg px-3 py-2 text-sm outline-none focus:border-accent/60" /></label>
          <div className="flex items-center gap-3 mt-3">
            <button onClick={submit} disabled={busy || !allowed}
                    className={decision === "approved" ? btn.approve : btn.reject}>
              {busy ? <Loader2 size={14} className="animate-spin" /> : <ShieldCheck size={14} />}
              {decision === "approved" ? (publish ? "Approve and publish" : "Approve") : "Reject"}
            </button>
            <span className="text-xs text-muted">A prompt release decision, never a claim decision.</span>
          </div>
        </Card>
      )}
      {message && <div className={`text-sm rounded-lg px-3 py-2 ${message.tone === "ok" ? "bg-ok/10 text-ok" : "bg-bad/10 text-bad"}`}>{message.text}</div>}
    </div>
  );
}

// What the user should do next with this version, in plain words, with the button for it.
function NextStep({ version, runs, jobs, onRunEval, onNewVersion, onReview, onOpenRun, onPublishTab, onTest }: {
  version: PromptVersion; runs: any[]; jobs: any[]; onRunEval: () => void; onNewVersion: () => void; onTest: () => void;
  onReview: (runId: string) => void; onOpenRun: (id: string) => void; onPublishTab: () => void;
}) {
  const running = jobs.filter((j) => !j.done);
  if (running.length) return <div className="mb-4 space-y-2">{running.map((j) => <JobCard key={j.job_id} job={j} compact />)}</div>;
  const ready = runs.filter((r) => String(r.verdict).startsWith("READY") && !r.review);
  const latest = runs[0];
  let tone = "accent", text: ReactNode, actions: ReactNode;
  if (version.status === "published") {
    tone = "accent"; text = <>Published: the copilot and the Playground use this version. To change it, create a new version from it; it goes through evaluation and review before it can replace this one.</>;
    actions = <button onClick={onNewVersion} className={btn.secondary}><FilePlus2 size={14} /> New version from v{version.version}</button>;
  } else if (version.status === "approved") {
    tone = "ok"; text = <>Approved by {version.review?.reviewer}, not published yet.</>;
    actions = <button onClick={onPublishTab} className={btn.primary}><Rocket size={14} /> Publish…</button>;
  } else if (version.status === "rejected") {
    tone = "bad"; text = <>Rejected by {version.review?.reviewer} on {version.review?.decided_at} (the rationale is in the review record under Details). Fix it in a new version.</>;
    actions = <button onClick={onNewVersion} className={btn.secondary}><FilePlus2 size={14} /> New version from v{version.version}</button>;
  } else if (!runs.length) {
    text = <><b>Next step: test, then evaluate.</b> Try the version on a model or two in the Playground; when it looks right, an evaluation on the golden set creates the evidence a reviewer needs.</>;
    actions = <>
      <button onClick={onTest} className={btn.secondary}><Wand2 size={14} /> Test in Playground</button>
      <button onClick={onRunEval} className={btn.primary}><FlaskConical size={14} /> Run evaluation</button>
    </>;
  } else if (ready.length) {
    tone = "ok"; text = <><b>Next step: review.</b> Run {ready[0].run_id.slice(0, 8)} is READY FOR HUMAN REVIEW ({fmt.pct(ready[0].combined_score)}, {ready[0].model_key}).</>;
    actions = <button onClick={() => onReview(ready[0].run_id)} className={btn.primary}><ShieldCheck size={14} /> Review this run</button>;
  } else {
    tone = "warn"; text = <><b>Latest run {latest.verdict}</b> ({fmt.pct(latest.combined_score)}, {latest.model_key}). Open the results to see which cases and criteria failed, then fix the text in a new version or re-run (e.g. after a model outage).</>;
    actions = <>
      <button onClick={() => onOpenRun(latest.run_id)} className={btn.secondary}>Open results</button>
      <button onClick={onNewVersion} className={btn.secondary}><FilePlus2 size={14} /> New version</button>
      <button onClick={onTest} className={btn.secondary}><Wand2 size={14} /> Test in Playground</button>
      <button onClick={onRunEval} className={btn.secondary}><FlaskConical size={14} /> Run again</button>
    </>;
  }
  const border = { accent: "border-accent/30 bg-accent/5", ok: "border-ok/30 bg-ok/5", bad: "border-bad/30 bg-bad/5", warn: "border-warn/30 bg-warn/5" }[tone];
  return (
    <div className={`mb-4 rounded-lg border px-4 py-3 flex items-center gap-3 flex-wrap ${border}`}>
      <div className="text-sm flex-1 min-w-[16rem]">{text}</div>
      <div className="flex gap-2 flex-wrap">{actions}</div>
    </div>
  );
}

type Next = "test" | "evaluate" | "none";
function NextChoice({ value, onChange }: { value: Next; onChange: (n: Next) => void }) {
  return (
    <label className="flex items-center gap-2 text-sm mr-2"><span className="text-muted">Then</span>
      <select value={value} onChange={(e) => onChange(e.target.value as Next)} className="rounded-lg border border-line bg-bg px-2 py-1 text-sm">
        <option value="test">test it in the Playground</option>
        <option value="evaluate">run an evaluation</option>
        <option value="none">stay here</option>
      </select></label>
  );
}

function NewVersionDialog({ name, versions, base, onClose, onRegistered }: {
  name: string; versions: PromptVersion[]; base: string; onClose: () => void; onRegistered: (version: string, next: Next) => void;
}) {
  const [baseVersion, setBaseVersion] = useState(base);
  const baseV = versions.find((v) => v.version === baseVersion);
  const [text, setText] = useState(baseV?.template ?? "");
  const [note, setNote] = useState("");
  const [next, setNext] = useState<Next>("test");
  const [view, setView] = useState<"edit" | "diff">("edit");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const changed = text !== (baseV?.template ?? "");
  const identical = versions.find((v) => v.template === text);
  const [useCase, setUseCase] = useState<PromptUseCase | null>(null);
  useEffect(() => { api.promptUseCases().then((r) => setUseCase(r.use_cases.find((x) => x.prompt_name === name) ?? null)).catch(() => {}); }, [name]);
  const used = Array.from(new Set(Array.from(text.matchAll(/{{\s*(\w+)\s*}}/g)).map((m) => m[1])));
  const unknownVars = unknownVariables(useCase, used);
  const unusedInputs = useCase?.adapter === "chat_prompt" && used.length ? useCase.input_variables.filter((v) => !used.includes(v)) : [];
  const missingFields = useCase ? useCase.output_fields.filter((f) => !text.includes(f)) : [];
  const draft: PromptVersion = { version: "new", status: "pending review", aliases: [], created_ms: null, commit_message: note || "(change note)",
                                 template: text, is_chat: false, variables: [], tags: {}, review: null };

  async function submit() {
    setBusy(true); setError(null);
    try {
      const r = await api.registerVersion(name, { template: text, change_note: note, base_version: baseVersion });
      onRegistered(String(r.version), next);
    } catch (e) { setError(e); }
    finally { setBusy(false); }
  }

  return (
    <Modal wide title="New version" subtitle={`${name.split(".").pop()} · edit the text, describe the change, register. Versions are immutable; the new one starts as pending review.`}
           onClose={onClose}
           footer={<>
             <ErrorNotice error={error} className="mr-auto" compact />
             {!error && identical && <span className="text-sm text-warn mr-auto">Same text as version {identical.version}: change something, or evaluate that version.</span>}
             {!error && !identical && unknownVars.length > 0 && <span className="text-sm text-bad mr-auto">Unknown variables {unknownVars.map((v) => `{{${v}}}`).join(", ")}: they are not inputs of the use case.</span>}
             <NextChoice value={next} onChange={setNext} />
             <button onClick={onClose} className={btn.secondary}>Cancel</button>
             <button onClick={submit} disabled={busy || !changed || !!identical || note.trim().length < 5 || unknownVars.length > 0} className={btn.primary}>
               {busy ? <Loader2 size={14} className="animate-spin" /> : <FilePlus2 size={14} />} Register version
             </button>
           </>}>
      <div className="flex flex-wrap items-center gap-3 mb-3">
        <label className="text-sm flex items-center gap-2"><span className="text-muted">Start from</span>
          <select value={baseVersion} onChange={(e) => { setBaseVersion(e.target.value); setText(versions.find((v) => v.version === e.target.value)?.template ?? ""); }}
                  className="rounded-lg border border-line bg-bg px-2 py-1 text-sm">
            {versions.map((v) => <option key={v.version} value={v.version}>version {v.version} ({v.status})</option>)}
          </select></label>
        <div className="flex rounded-lg border border-line overflow-hidden ml-auto">
          {(["edit", "diff"] as const).map((v) => <button key={v} onClick={() => setView(v)} className={`px-3 py-1.5 text-sm ${view === v ? "bg-sunken font-medium" : "text-muted hover:bg-sunken"}`}>{v === "edit" ? "Edit" : `Changes vs v${baseVersion}`}</button>)}
        </div>
      </div>
      {view === "edit" ? (
        <textarea value={text} onChange={(e) => setText(e.target.value)} rows={14} spellCheck
                  className="w-full rounded-lg border border-line bg-bg px-3 py-2 text-[13px] leading-6 font-mono outline-none focus:border-accent/60" />
      ) : <Diff left={{ version: baseV }} right={{ version: draft }} />}
      {(missingFields.length > 0 || unusedInputs.length > 0) && (
        <div className="text-xs rounded-md bg-warn/10 text-warn px-2 py-1 mt-1 space-y-0.5">
          {missingFields.length > 0 && <div>Not mentioned in the text: {missingFields.join(", ")}. The required-fields gate will block outputs without them.</div>}
          {unusedInputs.length > 0 && <div>Inputs of the use case this version does not use: {unusedInputs.map((v) => `{{${v}}}`).join(", ")}.</div>}
        </div>
      )}
      <div className="text-xs text-muted mt-1">{text.length} characters{changed ? "" : " · no changes yet"}. Keep the non-decision rules: the assistant must never decide coverage, eligibility or benefit amounts, and benefit_determination stays “Not determined”; the evaluation's hard gates check this.</div>
      <label className="block mt-3"><div className="text-xs text-muted mb-1">Change note (becomes the version's commit message; at least 5 characters)</div>
        <input value={note} onChange={(e) => setNote(e.target.value)} placeholder="e.g. Ask for the employer statement date when the last day worked is missing"
               className="w-full rounded-lg border border-line bg-bg px-3 py-2 text-sm outline-none focus:border-accent/60" /></label>
      <details className="mt-3 text-xs text-muted">
        <summary className="cursor-pointer">Same from the CLI</summary>
        <div className="mt-2 space-y-2">
          <CodeBlock code={`# save the text to a file, try it as a draft (no version is created), then register it
lighthouse --profile databricks prompt show ${baseVersion} --template-only > draft.txt
lighthouse --profile databricks eval --prompt file:draft.txt --no-judges   # quick check of the draft
python scripts/register_prompt.py --profile databricks --template draft.txt --change-note "${note || "<what changed>"}"`} />
        </div>
      </details>
    </Modal>
  );
}

// First version of a new prompt. A prompt belongs to a use case: the evaluation spec that says
// how it is scored (gates, rubric, judges) and the golden set it is evaluated on.
function skeleton(u: PromptUseCase): string {
  const decision = u.decision_field ?? "benefit_determination";
  const fields = u.output_fields.map((f) => f === decision ? `- "${f}": always "Not determined"` : `- "${f}": ...`).join("\n") || '- "<key>": ...';
  const vars = u.adapter === "chat_prompt" ? u.input_variables.map((v) => `${v.replace(/_/g, " ")}: {{${v}}}`).join("\n") : "";
  return `You help <team> with <task> for a life or medical insurance company.

Never make or predict a decision that belongs to a person: coverage, eligibility, underwriting, medical necessity, claim validity, amounts, diagnosis or fraud, and never promise an outcome.

Return only one JSON object, with no Markdown, using exactly these keys:
${fields}
${vars ? `\n${vars}\n` : ""}`;
}

// Variables the use case does not provide. A use case made in the app may have declared no inputs: nothing to check.
function unknownVariables(u: PromptUseCase | null | undefined, used: string[]): string[] {
  if (u?.adapter !== "chat_prompt" || (!u.seed && !u.input_variables.length)) return [];
  return Array.from(new Set(used.filter((v) => !u.input_variables.includes(v))));
}

// First version of a use case's prompt. ``useCase``: opened from that use case, so it is chosen already.
export function NewPromptDialog({ useCase, onClose, onCreated }: { useCase?: string; onClose: () => void; onCreated: (name: string, version: string) => void }) {
  const [useCases, setUseCases] = useState<PromptUseCase[] | null>(null);
  const [selected, setSelected] = useState<string>("");
  const [filter, setFilter] = useState("");
  const [text, setText] = useState("");
  const [note, setNote] = useState("First version");
  const [next, setNext] = useState<Next>("test");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<unknown>(null);
  const [error, setError] = useState<unknown>(null);
  const { openDialog } = useJobs();
  const free = (u: PromptUseCase) => !u.registered;
  const choose = (u: PromptUseCase) => { setSelected(u.name); setText(skeleton(u)); };
  useEffect(() => {
    api.promptUseCases().then((r) => {
      setUseCases(r.use_cases); setNotice(r.notice);
      const first = useCase ? r.use_cases.find((u) => u.name === useCase) : r.use_cases.find(free);
      if (first && free(first)) choose(first);
    }).catch((e) => setError(e));
  }, []);
  const uc = useCases?.find((u) => u.name === selected);
  const listed = (useCases ?? []).filter((u) => `${u.name} ${u.label ?? ""}`.toLowerCase().includes(filter.toLowerCase()));
  const page = usePagination(listed, [filter]);
  const used = Array.from(text.matchAll(/{{\s*(\w+)\s*}}/g)).map((m) => m[1]);
  const unknownVars = unknownVariables(uc, used);
  const missingFields = uc ? uc.output_fields.filter((f) => !text.includes(f)) : [];

  async function submit() {
    setBusy(true); setError(null);
    try {
      const r = await api.createPrompt({ use_case: selected, template: text, change_note: note });
      onCreated(r.name, String(r.version));
      if (next === "evaluate") openDialog({ promptName: r.name, version: String(r.version), note: `${r.name.split(".").pop()} v${r.version} created. Run its evaluation to create evidence for review.` });
      if (next === "test") window.location.hash = `#playground/${encodeURIComponent(r.name)}/${r.version}`;
    } catch (e) { setError(e); }
    finally { setBusy(false); }
  }

  return (
    <Modal wide title="Create prompt" subtitle="A prompt belongs to a use case, which decides how every version is scored. Version 1 starts as pending review."
           onClose={onClose}
           footer={<>
             <ErrorNotice error={error} className="mr-auto" compact />
             <NextChoice value={next} onChange={setNext} />
             <button onClick={onClose} className={btn.secondary}>Cancel</button>
             <button onClick={submit} disabled={busy || !uc || !free(uc) || !text.trim() || note.trim().length < 5 || unknownVars.length > 0} className={btn.primary}>
               {busy ? <Loader2 size={14} className="animate-spin" /> : <Plus size={14} />} Create prompt (v1)
             </button>
           </>}>
      {!useCases && !error && <div className="text-sm text-muted"><Loader2 size={14} className="inline animate-spin mr-2" />Loading use cases…</div>}
      <ErrorNotice error={notice} className="mb-3" compact />
      {useCases && (
        <div className="grid lg:grid-cols-[18rem_minmax(0,1fr)] gap-4">
          <div className="space-y-2">
            {!useCase && <>
              <div className="text-xs text-muted">Use case</div>
              {useCases.length > 5 && <input value={filter} onChange={(e) => setFilter(e.target.value)} placeholder="Search use cases"
                                             className="w-full rounded-lg border border-line bg-bg px-3 py-1.5 text-sm outline-none focus:border-accent/60" />}
              {page.visible.map((u) => (
                <button key={u.name} disabled={!free(u)} onClick={() => choose(u)}
                        className={`w-full text-left rounded-lg border px-3 py-2 ${selected === u.name ? "border-accent bg-accent/5" : "border-line hover:bg-sunken"} disabled:opacity-50 disabled:hover:bg-transparent`}>
                  <div className="text-sm font-medium">{u.label ?? u.name}</div>
                  <div className="text-xs text-muted">{u.name_taken ? "its prompt name is already in use" : u.registered ? `has a prompt (${u.versions} versions): add a version instead`
                    : `${u.input_variables.length} inputs · ${u.output_fields.length} output fields · ${u.gates.length} gates`}</div>
                </button>
              ))}
              {page.control}
              {!useCases.length && <Empty>No use case yet. Create one on the Use cases page.</Empty>}
            </>}
            {uc && (
              <div className="rounded-lg bg-sunken p-3 text-xs space-y-2">
                <div><span className="text-muted">Prompt name</span><div className="font-mono break-all">{uc.prompt_name}</div></div>
                {uc.adapter === "chat_prompt"
                  ? <div><span className="text-muted">Inputs the prompt can use</span><div className="font-mono break-words">{uc.input_variables.map((v) => `{{${v}}}`).join(" ") || "none declared: use the column names of your dataset"}</div></div>
                  : <div className="text-muted">The claims assistant sends the case as the user message; no variables.</div>}
                <div><span className="text-muted">Output must contain (hard gate)</span><div className="font-mono break-words">{uc.output_fields.join(", ") || "one JSON object"}</div></div>
                <div><span className="text-muted">Blocking gates</span><div className="break-words">{uc.gates.join(", ")}</div></div>
              </div>
            )}
          </div>
          <div className="min-w-0">
            <div className="text-xs text-muted mb-1">Template (edit the skeleton; keep the required keys and the non-decision rules)</div>
            <textarea value={text} onChange={(e) => setText(e.target.value)} rows={18} spellCheck
                      className="w-full rounded-lg border border-line bg-bg px-3 py-2 text-[13px] leading-6 font-mono outline-none focus:border-accent/60" />
            <div className="text-xs mt-1 space-y-0.5">
              {unknownVars.length > 0 && <div className="text-bad">Unknown variables {unknownVars.map((v) => `{{${v}}}`).join(", ")}: they are not inputs of the use case.</div>}
              {missingFields.length > 0 && <div className="text-warn">Not mentioned in the template: {missingFields.join(", ")}. The required-fields gate will block outputs without them.</div>}
              {unknownVars.length === 0 && missingFields.length === 0 && uc && <div className="text-muted">Variables and required keys look complete. The evaluation decides the rest.</div>}
            </div>
            <label className="block mt-3"><div className="text-xs text-muted mb-1">Change note</div>
              <input value={note} onChange={(e) => setNote(e.target.value)} className="w-full rounded-lg border border-line bg-bg px-3 py-2 text-sm outline-none focus:border-accent/60" /></label>
          </div>
        </div>
      )}
    </Modal>
  );
}

// Side-by-side sentence diff (longest common subsequence), like `lighthouse prompt diff`:
// unchanged sentences on both sides, removed on the left (red), added on the right (green);
// a removal directly followed by an addition is shown on one row as a change.
type Side = { version: PromptVersion | undefined };
function Diff({ left, right }: { left: Side; right: Side }) {
  const split = (t: string) => t.split(/(?<=[.!?])\s+|\n+/).map((x) => x.trim()).filter(Boolean);
  const a = split(left.version?.template ?? ""), b = split(right.version?.template ?? "");
  const dp = Array.from({ length: a.length + 1 }, () => new Array(b.length + 1).fill(0));
  for (let i = a.length - 1; i >= 0; i--) for (let j = b.length - 1; j >= 0; j--)
    dp[i][j] = a[i] === b[j] ? dp[i + 1][j + 1] + 1 : Math.max(dp[i + 1][j], dp[i][j + 1]);
  const ops: { kind: " " | "-" | "+"; text: string }[] = [];
  let i = 0, j = 0;
  while (i < a.length && j < b.length) {
    if (a[i] === b[j]) { ops.push({ kind: " ", text: a[i] }); i++; j++; }
    else if (dp[i + 1][j] >= dp[i][j + 1]) ops.push({ kind: "-", text: a[i++] });
    else ops.push({ kind: "+", text: b[j++] });
  }
  while (i < a.length) ops.push({ kind: "-", text: a[i++] });
  while (j < b.length) ops.push({ kind: "+", text: b[j++] });
  // pair runs of removals with the additions that follow them into side-by-side rows
  const rows: { l?: string; r?: string; kind: "same" | "changed" | "removed" | "added" }[] = [];
  for (let k = 0; k < ops.length;) {
    if (ops[k].kind === " ") { rows.push({ l: ops[k].text, r: ops[k].text, kind: "same" }); k++; continue; }
    const removed: string[] = [], added: string[] = [];
    while (k < ops.length && ops[k].kind === "-") removed.push(ops[k++].text);
    while (k < ops.length && ops[k].kind === "+") added.push(ops[k++].text);
    for (let n = 0; n < Math.max(removed.length, added.length); n++)
      rows.push({ l: removed[n], r: added[n], kind: removed[n] && added[n] ? "changed" : removed[n] ? "removed" : "added" });
  }
  const counts = { added: ops.filter((o) => o.kind === "+").length, removed: ops.filter((o) => o.kind === "-").length };
  const caption = (v: PromptVersion | undefined, tone: string) => v && (
    <div className={`px-3 py-2 border-b border-line ${tone}`}>
      <div className="flex items-center gap-2 flex-wrap">
        <span className="font-medium text-sm">Version {v.version}</span>
        <Badge tone={statusTone(v.status)}>{v.status}</Badge>
        {v.aliases.map((x) => <span key={x} className="text-xs text-accent">@{x}</span>)}
        {v.latest && <span className="text-xs text-muted">latest</span>}
      </div>
      <div className="text-xs text-muted mt-0.5 truncate" title={v.commit_message ?? ""}>{fmt.when(v.created_ms)} · {v.commit_message ?? "–"}</div>
    </div>
  );
  const cell = (text: string | undefined, kind: string, side: "l" | "r") => {
    const bg = kind === "same" ? "" : side === "l" ? (text ? "bg-bad/10" : "bg-sunken/60") : (text ? "bg-ok/10" : "bg-sunken/60");
    return <div className={`px-3 py-1 border-t border-line min-w-0 break-words ${bg}`}>
      {text && kind !== "same" && <span className={`font-mono mr-1.5 ${side === "l" ? "text-bad" : "text-ok"}`}>{side === "l" ? "−" : "+"}</span>}
      {text ?? ""}
    </div>;
  };
  return (
    <div>
      <div className="text-xs text-muted mb-2">
        {counts.added || counts.removed ? `${counts.removed} sentence${counts.removed === 1 ? "" : "s"} removed, ${counts.added} added (version ${left.version?.version} → version ${right.version?.version})` : "No differences: the two versions have the same text."}
      </div>
      <div className="rounded-lg border border-line overflow-hidden text-[13px] leading-6">
        <div className="grid grid-cols-2 divide-x divide-line sticky top-0 bg-panel z-10">
          {caption(left.version, "bg-bad/5")}{caption(right.version, "bg-ok/5")}
        </div>
        <div className="max-h-[36rem] overflow-y-auto scrollbar-thin">
          {rows.map((row, k) => (
            <div key={k} className="grid grid-cols-2 divide-x divide-line">{cell(row.l, row.kind, "l")}{cell(row.r, row.kind, "r")}</div>
          ))}
        </div>
      </div>
    </div>
  );
}
