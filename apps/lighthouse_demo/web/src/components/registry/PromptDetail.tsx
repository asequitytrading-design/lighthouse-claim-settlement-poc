import { ReactNode, useEffect, useState } from "react";
import { useAccess } from "../Access";
import { Archive, ArrowLeft, Copy, FlaskConical, GitCompare, Loader2, Pencil, Share2, Wand2 } from "lucide-react";
import { fmt, PromptVersion } from "../../api";
import Page, { Card } from "../Page";
import { Badge, btn, Empty, ErrorNotice, IconButton, JsonView, KeyValues, statusTone, Tabs, usePagination } from "../ui";
import { JobCard, useJobs } from "../EvalJobs";
import { CloneDialog, ShareDialog, SharedNotice } from "../PromptSharing";
import { Tab, STATUS_FILTERS } from "./shared";
import { Lifecycle } from "./Lifecycle";
import { RunsTable } from "./RunsTable";
import { Review, NextStep } from "./Review";
import { RetireVersionsDialog } from "./RetireVersionsDialog";
import { NewVersionDialog } from "./NewVersionDialog";
import { Diff } from "./Diff";
import { usePromptVersions } from "./usePrompts";

export function PromptDetail({
  name,
  version,
  runId,
  onBack,
  onRoute,
  onOpenRun,
  onTest,
}: {
  name: string;
  version?: string;
  runId?: string;
  onBack: () => void;
  onRoute: (p: string[]) => void;
  onOpenRun: (id: string) => void;
  onTest: (name: string, version: string) => void;
}) {
  const { can, canOwn } = useAccess();
  const [retiring, setRetiring] = useState<PromptVersion | null>(null);
  const [status, setStatus] = useState<(typeof STATUS_FILTERS)[number]>("all");
  const [tab, setTab] = useState<Tab>(runId ? "review" : "template");
  const [compareWith, setCompareWith] = useState<string>("");
  const [dialog, setDialog] = useState<"share" | "clone" | null>(null);
  const [editing, setEditing] = useState<string | null>(null); // base version of the Edit prompt editor
  const { jobs, openDialog } = useJobs();
  const { data, error, load, promptJobs } = usePromptVersions(name, jobs);

  const versions = data?.versions ?? [];
  const selected = versions.find((v) => v.version === version) ?? versions[0];
  const select = (v: string, run?: string) => onRoute([encodeURIComponent(name), v, ...(run ? [run] : [])]);
  const runs = (data?.eval_runs ?? []).filter((r) => selected && String(r.prompt_version) === selected.version);
  const listed = versions.filter((v) => status === "all" || v.status === status);
  const versionPage = usePagination(listed, [status, name]);
  useEffect(() => {
    if (selected && !compareWith) setCompareWith(versions.find((v) => v.version !== selected.version)?.version ?? "");
  }, [selected?.version, versions.length]);
  const runEval = (v: string, note?: string) =>
    openDialog({ promptName: name, version: v, note, versions: versions.filter((x) => x.status !== "retired").map((x) => x.version) });
  const versionJobs = promptJobs.filter((j) => selected && j.version === selected.version);
  // the role and this prompt's org and owner decide (from the server); the role alone while it is loading
  const retiredVersion = selected?.status === "retired"; // retired is final (ADR-037): no edit, test or evaluation
  const mayEdit = (data?.can_edit ?? true) && canOwn("prompt.edit") && !retiredVersion;
  const mayRetire = (data?.can_retire ?? true) && canOwn("prompt.version.retire") && !retiredVersion;
  const mayRetirePrompt = (data?.can_retire_prompt ?? true) && canOwn("prompt.retire");
  const outside = data?.access === "outside"; // from another organization: the text and versions only
  const readOnly = outside || data?.access === "view";
  const mayRun = !!data && can("eval.run") && !readOnly && !retiredVersion;
  const mayClone = !!data && can("prompt.create") && can("usecase.create") && !retiredVersion;
  useEffect(() => {
    if (outside && tab !== "template" && tab !== "compare" && tab !== "details") setTab("template");
  }, [outside, tab]);

  return (
    <Page
      title={name.split(".").pop() ?? name}
      subtitle={
        [
          name.includes(".") ? name : null,
          data?.access === "owner" ? "Owned by you" : data?.owner ? `Owned by ${data.owner}` : data?.access ? "No owner" : null,
        ]
          .filter(Boolean)
          .join(" · ") || undefined
      }
      actions={
        <div className="flex flex-wrap items-center justify-end gap-2">
          <button onClick={onBack} className={`${btn.back} mr-2`}>
            <ArrowLeft size={15} /> All prompts
          </button>
          {selected && !retiredVersion && !outside && can("playground.run") && (
            <button
              onClick={() => onTest(name, selected.version)}
              className={btn.secondary}
              title="Try this version on a model before evaluating it"
            >
              <Wand2 size={14} /> Test in Playground
            </button>
          )}
          {selected && mayRun && (
            <button onClick={() => runEval(selected.version)} className={btn.secondary}>
              <FlaskConical size={14} /> Run evaluation
            </button>
          )}
          {selected && mayEdit && (
            <IconButton
              icon={Pencil}
              label="Edit prompt"
              tip="Edit: saving registers the next version"
              onClick={() => setEditing(selected.version)}
            />
          )}
          {data?.can_share && (
            <IconButton icon={Share2} label="Share" tip="Share: choose who can view or edit" onClick={() => setDialog("share")} />
          )}
          {selected && mayClone && (
            <IconButton icon={Copy} label="Clone" tip="Clone: make a copy of your own" onClick={() => setDialog("clone")} />
          )}
          {selected && !retiredVersion && (mayRetire || mayRetirePrompt) && (
            <IconButton
              icon={Archive}
              danger
              label="Retire"
              tip="Retire versions or the whole prompt"
              onClick={() => setRetiring(selected)}
            />
          )}
        </div>
      }
    >
      {dialog === "share" && (
        <ShareDialog
          name={name}
          onClose={() => {
            setDialog(null);
            load();
          }}
        />
      )}
      {dialog === "clone" && selected && (
        <CloneDialog
          name={name}
          version={selected.version}
          outside={outside}
          onClose={() => setDialog(null)}
          onCloned={(n, v) => {
            setDialog(null);
            setTab("template");
            onRoute([encodeURIComponent(n), v]);
          }}
        />
      )}
      {retiring && (
        <RetireVersionsDialog
          name={name}
          versions={versions}
          evalRuns={data?.eval_runs ?? []}
          initial={retiring.version}
          canRetirePrompt={mayRetirePrompt}
          usedByAgents={data?.used_by_agents}
          onClose={() => setRetiring(null)}
          onRetired={() => {
            setRetiring(null);
            load().then(() => onRoute([encodeURIComponent(name)]));
          }}
        />
      )}
      {editing && selected && (
        <NewVersionDialog
          name={name}
          versions={versions}
          base={editing}
          onClose={() => setEditing(null)}
          onRegistered={(v, next) => {
            setEditing(null);
            load().then(() => {
              select(v);
              setTab("template");
              if (next === "evaluate") runEval(v, `Version ${v} registered. Run its evaluation to create evidence for review.`);
              if (next === "test") onTest(name, v);
            });
          }}
        />
      )}
      <ErrorNotice error={error} className="mb-4" />
      {version && data?.deleted_versions?.some((d) => d.version === version) && (
        <div className="mb-4 rounded-lg border border-line bg-sunken px-4 py-3 text-sm">
          Version {version} was deleted
          {(() => {
            const d = data.deleted_versions!.find((x) => x.version === version)!;
            return d.at ? ` on ${d.at.slice(0, 10)}` : "";
          })()}
          . Its evaluation runs and review decisions are kept under Evaluations. Showing version {versions[0]?.version}.
        </div>
      )}
      {!data && !error && (
        <div className="text-sm text-muted">
          <Loader2 size={14} className="inline animate-spin mr-2" />
          Loading versions…
        </div>
      )}
      {data && versions.length === 0 && (
        <div className="mb-4 rounded-lg border border-line bg-sunken px-4 py-3 text-sm">
          This prompt has no versions in the registry: it was deleted, or not created yet. Its evaluation runs and review decisions are kept
          under Evaluations.
        </div>
      )}
      {data && (
        <div className="grid md:grid-cols-[13rem_minmax(0,1fr)] xl:grid-cols-[16rem_minmax(0,1fr)] gap-4">
          <Card className="overflow-hidden self-start">
            <div className="px-3 py-2 border-b border-line flex flex-wrap gap-1">
              {STATUS_FILTERS.map((s) => (
                <button
                  key={s}
                  onClick={() => setStatus(s)}
                  className={`text-xs px-2 py-0.5 rounded-full border ${status === s ? "border-accent text-accent bg-accent/10" : "border-line text-muted hover:text-ink"}`}
                >
                  {s}
                </button>
              ))}
            </div>
            {versionPage.visible.map((v) => (
              <button
                key={v.version}
                onClick={() => select(v.version)}
                className={`w-full text-left px-3 py-2.5 border-t border-line first:border-0 hover:bg-sunken ${selected?.version === v.version ? "bg-sunken" : ""}`}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="font-medium">Version {v.version}</span>
                  <Badge tone={statusTone(v.status)}>{v.status}</Badge>
                </div>
                <div className="text-xs text-muted mt-0.5 truncate">{v.commit_message ?? "–"}</div>
                <div className="text-xs text-muted mt-0.5 flex flex-wrap gap-1.5">
                  {fmt.when(v.created_ms)}
                  {v.tags.lighthouse_registered_by && <span>· by {v.tags.lighthouse_registered_by}</span>}
                  {v.latest && <span>· latest</span>}
                  {v.aliases.map((a) => (
                    <span key={a} className="text-accent">
                      @{a}
                    </span>
                  ))}
                </div>
              </button>
            ))}
            {listed.length === 0 && <Empty>No {status} versions.</Empty>}
            {!!data.deleted_versions?.length && status === "all" && (
              <div
                className="px-3 py-2 border-t border-line text-xs text-muted"
                title="Removed from the registry; their evaluation runs, decisions and usage are kept as history"
              >
                Deleted: {data.deleted_versions.map((d) => `v${d.version}`).join(", ")}
              </div>
            )}
            {listed.length > 0 && <div className="[&_[data-testid=pagination]]:justify-center [&_label]:hidden">{versionPage.control}</div>}
          </Card>
          {selected && (
            <div className="min-w-0">
              {readOnly && (
                <SharedNotice from={outside ? data.from_org : null} mayClone={mayClone} mayTest={can("playground.run") && !outside} />
              )}
              {!outside && <Lifecycle version={selected} runs={runs} />}
              {!readOnly && (
                <NextStep
                  version={selected}
                  runs={runs}
                  jobs={versionJobs}
                  onTest={() => onTest(name, selected.version)}
                  onRunEval={mayRun ? () => runEval(selected.version) : undefined}
                  onNewVersion={mayEdit ? () => setEditing(selected.version) : undefined}
                  onReview={(id) => {
                    select(selected.version, id);
                    setTab("review");
                  }}
                  onOpenRun={onOpenRun}
                  onPublishTab={() => setTab("review")}
                />
              )}
              <Tabs
                value={tab}
                onChange={setTab}
                tabs={[
                  { id: "template", label: "Template" },
                  {
                    id: "compare",
                    label: (
                      <span className="inline-flex items-center gap-1">
                        <GitCompare size={13} /> Compare
                      </span>
                    ),
                  },
                  ...(outside
                    ? []
                    : [
                        { id: "evals" as Tab, label: `Evaluations (${runs.length})` },
                        { id: "review" as Tab, label: "Review & Publish" },
                      ]),
                  { id: "details", label: "Details" },
                ]}
              />
              {tab === "template" && (
                <Card className="p-4">
                  <div className="flex flex-wrap gap-2 text-xs text-muted mb-3">
                    <span>Inputs:</span>
                    {selected.variables.length ? selected.variables.map((v) => <Badge key={v}>{v}</Badge>) : <span>none</span>}
                  </div>
                  <JsonView value={selected.template} className="max-h-[32rem] text-[13px] leading-6" />
                </Card>
              )}
              {tab === "compare" && (
                <Card className="p-4">
                  <div className="flex flex-wrap items-center gap-2 text-sm mb-3">
                    <span className="text-muted">Compare</span>
                    <select
                      value={compareWith}
                      onChange={(e) => setCompareWith(e.target.value)}
                      className="rounded-lg border border-line bg-bg px-2 py-1 text-sm"
                    >
                      {versions
                        .filter((v) => v.version !== selected.version)
                        .map((v) => (
                          <option key={v.version} value={v.version}>
                            version {v.version} ({v.status})
                          </option>
                        ))}
                    </select>
                    <span className="text-muted">with version {selected.version}</span>
                  </div>
                  {compareWith ? (
                    (() => {
                      const other = versions.find((v) => v.version === compareWith);
                      const older = Number(compareWith) < Number(selected.version); // older on the left
                      return <Diff left={{ version: older ? other : selected }} right={{ version: older ? selected : other }} />;
                    })()
                  ) : (
                    <Empty>Only one version.</Empty>
                  )}
                </Card>
              )}
              {tab === "evals" && (
                <div className="space-y-3">
                  {versionJobs
                    .filter((j) => !j.done)
                    .map((j) => (
                      <JobCard key={j.job_id} job={j} />
                    ))}
                  <RunsTable
                    runs={runs}
                    onOpenRun={onOpenRun}
                    onReview={(id) => {
                      select(selected.version, id);
                      setTab("review");
                    }}
                    onRunEval={mayRun ? () => runEval(selected.version) : undefined}
                  />
                </div>
              )}
              {tab === "review" && (
                <Review
                  name={name}
                  version={selected}
                  runs={runs}
                  runId={runId}
                  onDone={() => load()}
                  onPickRun={(id) => select(selected.version, id)}
                  onOpenRun={onOpenRun}
                  onRunEval={mayRun ? () => runEval(selected.version) : undefined}
                  readOnly={readOnly}
                />
              )}
              {tab === "details" && (
                <Card className="p-4 space-y-4">
                  <KeyValues
                    rows={[
                      ["Name", name],
                      ["Version", selected.version],
                      ["Status", <Badge tone={statusTone(selected.status)}>{selected.status}</Badge>],
                      ["Aliases", selected.aliases.map((a) => `@${a}`).join(" ") || "–"],
                      ["Created (UTC)", fmt.when(selected.created_ms)],
                      ["Commit message", selected.commit_message],
                      ["Owner", data.owner ?? "–"],
                      ...(outside
                        ? [["Organization", data.from_org ?? "–"] as [string, ReactNode]]
                        : ([
                            ["Registered by", selected.tags.lighthouse_registered_by ?? "–"],
                            ["Used by agents", data.used_by_agents?.join(", ") || "–"],
                          ] as [string, ReactNode][])),
                    ]}
                  />
                  {!outside && (
                    <div>
                      <div className="text-xs text-muted mb-1">Review record (prompt version tags)</div>
                      {selected.review ? (
                        <JsonView value={selected.review} />
                      ) : (
                        <div className="text-sm text-muted">No decision recorded yet.</div>
                      )}
                    </div>
                  )}
                  {Object.keys(selected.tags).length > 0 && (
                    <div>
                      <div className="text-xs text-muted mb-1">Tags</div>
                      <JsonView value={selected.tags} />
                    </div>
                  )}
                </Card>
              )}
            </div>
          )}
        </div>
      )}
    </Page>
  );
}
