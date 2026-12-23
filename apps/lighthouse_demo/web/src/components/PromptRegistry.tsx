import { RowButton } from "./a11y";
import { ReactNode, useEffect, useMemo, useState } from "react";
import { useAccess } from "./Access";
import {
  Archive,
  ArrowLeft,
  CheckCircle2,
  ClipboardCheck,
  Copy,
  FilePlus2,
  FlaskConical,
  GitCompare,
  Loader2,
  Pencil,
  Plus,
  Rocket,
  Share2,
  ShieldCheck,
  Wand2,
  XCircle,
} from "lucide-react";
import { api, errorText, fmt, StatusFilters, PromptSummary, PromptUseCase, PromptVersion, PromptVersions } from "../api";
import Page, { Card } from "./Page";
import {
  Badge,
  btn,
  CodeBlock,
  Empty,
  ErrorNotice,
  IconButton,
  InfoButton,
  JsonView,
  KeyValues,
  MlflowLink,
  Modal,
  OpenButton,
  Stat,
  StatusFilter,
  statusTone,
  Tabs,
  usePagination,
  Verdict,
} from "./ui";
import { JobCard, useJobs } from "./EvalJobs";
import { ImpactView, useImpact } from "./Confirm";
import { AccessBadge, CloneDialog, ShareDialog, SharedNotice } from "./PromptSharing";
import { reviewQueueChanged } from "../lib/reviewQueue";

type Tab = "template" | "compare" | "evals" | "review" | "details";
const STATUS_FILTERS = ["all", "published", "approved", "pending review", "rejected", "retired"] as const;
const PROMPT_VIEWS = ["all", "published", "retired"]; // used until config/lifecycle.yaml's choices arrive (ADR-037)

// MLflow-style Prompt Registry with the Lighthouse review gate: evaluate -> review -> approve -> publish.
export default function PromptRegistry({
  route,
  onRoute,
  onOpenRun,
  onTest,
}: {
  route: string[];
  onRoute: (parts: string[]) => void;
  onOpenRun: (runId: string) => void;
  onTest: (name: string, version: string) => void;
}) {
  const [name, versionParam, runParam] = route;
  return name ? (
    <PromptDetail
      name={decodeURIComponent(name)}
      version={versionParam}
      runId={runParam}
      onBack={() => onRoute([])}
      onRoute={onRoute}
      onOpenRun={onOpenRun}
      onTest={onTest}
    />
  ) : (
    <PromptList onOpen={(n, v) => onRoute([encodeURIComponent(n), ...(v ? [v] : [])])} />
  );
}

function PromptList({ onOpen }: { onOpen: (name: string, version?: string) => void }) {
  const [prompts, setPrompts] = useState<PromptSummary[] | null>(null);
  const [creating, setCreating] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [filter, setFilter] = useState("");
  const [view, setView] = useState<string | null>(null);
  const [whose, setWhose] = useState<"all" | "mine" | "shared">("all");
  const [seesAll, setSeesAll] = useState(true);
  const [sharing, setSharing] = useState<string | null>(null);
  const [cloning, setCloning] = useState<PromptSummary | null>(null);
  const [filters, setFilters] = useState<StatusFilters | undefined>(undefined);
  // A prompt the app cannot read comes back as {name, short_name, error} without version lists: default them.
  useEffect(() => {
    api
      .promptsPage()
      .then((r) => {
        setFilters(r.filters);
        setSeesAll(r.sees_all !== false);
        setPrompts(
          r.prompts.map((p) => ({ ...p, approved_versions: p.approved_versions ?? [], pending_versions: p.pending_versions ?? [] })),
        );
      })
      .catch((e) => {
        setPrompts([]);
        setError(e);
      });
  }, []);
  const ofOthers = (p: PromptSummary) => p.access === "view" || p.access === "edit" || p.access === "outside";
  const shown = (prompts ?? []).filter(
    (p) =>
      (whose === "all" || (whose === "mine" ? p.access === "owner" : ofOthers(p))) &&
      (!filter || p.name.toLowerCase().includes(filter.toLowerCase())) &&
      (!view || view === "all" || (view === "retired" ? !!p.retired : !p.retired && !!p.published_version)),
  );
  const page = usePagination(shown, [filter, view, whose]);
  const approved = (prompts ?? []).flatMap((p) => p.approved_versions.map((v) => ({ p, v })));
  const { can, canOwn } = useAccess();
  const { openDialog } = useJobs();
  // a row's Edit or Retire: the prompt's versions are loaded first
  const [acting, setActing] = useState<{ kind: "edit" | "retire"; name: string; data: PromptVersions } | null>(null);
  const [loadingRow, setLoadingRow] = useState<string | null>(null);
  const reload = () =>
    api
      .prompts()
      .then((ps) =>
        setPrompts(ps.map((p) => ({ ...p, approved_versions: p.approved_versions ?? [], pending_versions: p.pending_versions ?? [] }))),
      )
      .catch((e) => setError(e));
  async function act(kind: "edit" | "retire", name: string) {
    setLoadingRow(`${kind}:${name}`);
    setError(null);
    try {
      setActing({ kind, name, data: await api.promptVersions(name) });
    } catch (e) {
      setError(e);
    } finally {
      setLoadingRow(null);
    }
  }
  const mayRetireRow = (p: PromptSummary) =>
    !p.retired && ((p.can_retire && canOwn("prompt.version.retire")) || (p.can_retire_prompt && canOwn("prompt.retire")));
  const mayClone = can("prompt.create") && can("usecase.create");
  const mayCloneRow = (p: PromptSummary) => mayClone && ofOthers(p) && !p.error && !p.retired;
  const showActions = (prompts ?? []).some(
    (p) => (p.can_edit && canOwn("prompt.edit")) || mayRetireRow(p) || p.can_share || mayCloneRow(p),
  );
  const showAccess = (prompts ?? []).some((p) => p.access);
  const columns = [
    "Name",
    "Latest version",
    "Published",
    "Awaiting review",
    "Owner",
    ...(showAccess ? ["Your access"] : []),
    "Last updated",
    ...(showActions ? ["Actions"] : []),
  ];

  return (
    <Page
      title="Prompt Registry"
      subtitle={seesAll ? "Every prompt and its versions" : "Your prompts and the ones shared with you"}
      info={
        <>
          {!seesAll && (
            <span className="block">
              You see the prompts you own and the ones somebody shared with you. Reviewers and administrators see every prompt of the
              organization.
            </span>
          )}
          <span className="block">A version goes live only after an evaluation and a person's approval.</span>
          <span className="block">
            Agents and the Playground use the <b>published</b> version, which MLflow calls <code>@champion</code>.
          </span>
        </>
      }
      actions={
        can("prompt.create") ? (
          <button onClick={() => setCreating(true)} className={btn.primary}>
            <Plus size={14} /> Create prompt
          </button>
        ) : undefined
      }
    >
      {creating && (
        <NewPromptDialog
          onClose={() => setCreating(false)}
          onCreated={(n, v) => {
            setCreating(false);
            onOpen(n, v);
          }}
        />
      )}
      {acting?.kind === "edit" && acting.data.versions.length > 0 && (
        <NewVersionDialog
          name={acting.name}
          versions={acting.data.versions}
          base={(acting.data.versions.find((v) => v.status !== "retired") ?? acting.data.versions[0]).version}
          onClose={() => setActing(null)}
          onRegistered={(v, next) => {
            const name = acting.name;
            setActing(null);
            if (next === "evaluate")
              openDialog({
                promptName: name,
                version: v,
                versions: [v, ...acting.data.versions.map((x) => x.version)],
                note: `Version ${v} registered. Run its evaluation to create evidence for review.`,
              });
            if (next === "test") window.location.hash = `#playground/${encodeURIComponent(name)}/${v}`;
            else onOpen(name, v);
          }}
        />
      )}
      {acting?.kind === "retire" && (
        <RetireVersionsDialog
          name={acting.name}
          versions={acting.data.versions}
          evalRuns={acting.data.eval_runs}
          canRetirePrompt={!!acting.data.can_retire_prompt && canOwn("prompt.retire")}
          usedByAgents={acting.data.used_by_agents}
          onClose={() => setActing(null)}
          onRetired={() => {
            setActing(null);
            reload();
          }}
        />
      )}
      {sharing && (
        <ShareDialog
          name={sharing}
          onClose={() => {
            setSharing(null);
            reload();
          }}
        />
      )}
      {cloning && (
        <CloneDialog
          name={cloning.name}
          version={cloning.published_version ?? cloning.latest_version ?? "1"}
          outside={cloning.access === "outside"}
          onClose={() => setCloning(null)}
          onCloned={(n, v) => {
            setCloning(null);
            onOpen(n, v);
          }}
        />
      )}
      <ErrorNotice error={error} className="mb-4" />
      <div className="grid md:grid-cols-3 gap-4 mb-4">
        {[
          ["Prompts", prompts?.length],
          ["Approved versions", approved.length],
          ["Awaiting review", (prompts ?? []).reduce((a, p) => a + p.pending_versions.length, 0)],
        ].map(([l, v]) => (
          <Stat key={String(l)} label={String(l)} value={prompts ? v : "…"} />
        ))}
      </div>
      <Card className="overflow-hidden">
        <div className="px-4 py-3 border-b border-line flex flex-wrap items-center justify-between gap-3">
          <div className="text-sm font-medium">Prompts</div>
          {showAccess && (
            <div className="flex gap-1 rounded-lg border border-line p-0.5 text-sm" role="group" aria-label="Owner">
              {(
                [
                  ["all", "All"],
                  ["mine", "Mine"],
                  ["shared", "Shared with me"],
                ] as const
              ).map(([k, l]) => (
                <button
                  key={k}
                  onClick={() => setWhose(k)}
                  aria-pressed={whose === k}
                  className={`px-2.5 py-1 rounded-md ${whose === k ? "bg-sunken font-medium text-ink" : "text-muted hover:text-ink"}`}
                >
                  {l}
                </button>
              ))}
            </div>
          )}
          <div className="ml-auto">
            <StatusFilter filters={filters} fallback={PROMPT_VIEWS} value={view} onChange={setView} />
          </div>
          <input
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
            placeholder="Search prompts"
            aria-label="Search prompts"
            className="rounded-lg border border-line bg-bg px-3 py-1.5 text-sm outline-none focus:border-accent/60 w-64"
          />
        </div>
        <div className="overflow-x-auto scrollbar-thin">
          <table className="w-full text-sm">
            <thead className="text-xs text-muted">
              <tr>
                {columns.map((h) => (
                  <th key={h || "actions"} className="text-left font-medium px-4 py-2">
                    {h}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {prompts == null && (
                <tr>
                  <td colSpan={columns.length} className="px-4 py-3 text-muted">
                    <Loader2 size={14} className="inline animate-spin mr-2" />
                    Loading registry…
                  </td>
                </tr>
              )}
              {page.visible.map((p) => (
                <tr key={p.name} onClick={() => onOpen(p.name)} className="border-t border-line cursor-pointer hover:bg-sunken">
                  <td className="px-4 py-2.5">
                    <div className="font-medium">
                      <RowButton>{p.short_name}</RowButton>
                    </div>
                    {p.name !== p.short_name && <div className="text-xs text-muted">{p.name}</div>}
                    {p.error && <div className="text-xs text-bad mt-0.5">{p.error}</div>}
                  </td>
                  <td className="px-4 py-2.5">{p.latest_version ? `v${p.latest_version}` : "–"}</td>
                  <td className="px-4 py-2.5">
                    {p.retired ? (
                      <Badge tone={statusTone("retired")}>retired</Badge>
                    ) : p.published_version ? (
                      <Badge tone="accent">v{p.published_version}</Badge>
                    ) : (
                      <span className="text-muted text-xs">not published</span>
                    )}
                  </td>
                  <td className="px-4 py-2.5">
                    <div className="flex gap-1 flex-wrap">
                      {p.pending_versions.map((v) => (
                        <Badge key={v} tone="warn">
                          v{v}
                        </Badge>
                      ))}
                    </div>
                  </td>
                  <td className="px-4 py-2.5 text-muted whitespace-nowrap">
                    {p.access === "owner" ? "You" : (p.owner ?? (p.access ? "No owner" : (p.created_by ?? "–")))}
                  </td>
                  {showAccess && (
                    <td className="px-4 py-2.5">
                      <AccessBadge access={p.access} from={p.from_org} />
                    </td>
                  )}
                  <td className="px-4 py-2.5 text-muted">{fmt.when(p.updated_ms)}</td>
                  {showActions && (
                    <td className="px-4 py-2 text-right whitespace-nowrap" onClick={(e) => e.stopPropagation()}>
                      <div className="inline-flex gap-1">
                        {p.can_edit && canOwn("prompt.edit") && !p.error && !p.retired && (
                          <IconButton
                            icon={Pencil}
                            label={`Edit ${p.short_name}`}
                            tip="Edit: saving registers the next version"
                            onClick={() => act("edit", p.name)}
                            disabled={!!loadingRow}
                            busy={loadingRow === `edit:${p.name}`}
                          />
                        )}
                        {p.can_share && !p.error && !p.retired && (
                          <IconButton
                            icon={Share2}
                            label={`Share ${p.short_name}`}
                            tip="Share: choose who can view or edit"
                            onClick={() => setSharing(p.name)}
                          />
                        )}
                        {mayCloneRow(p) && (
                          <IconButton
                            icon={Copy}
                            label={`Clone ${p.short_name}`}
                            tip="Clone: make a copy of your own"
                            onClick={() => setCloning(p)}
                          />
                        )}
                        {mayRetireRow(p) && !p.error && (
                          <IconButton
                            icon={Archive}
                            danger
                            label={`Retire ${p.short_name}`}
                            tip="Retire versions or the whole prompt"
                            onClick={() => act("retire", p.name)}
                            disabled={!!loadingRow}
                            busy={loadingRow === `retire:${p.name}`}
                          />
                        )}
                      </div>
                    </td>
                  )}
                </tr>
              ))}
              {prompts && shown.length === 0 && (
                <tr>
                  <td colSpan={columns.length}>
                    <Empty>
                      {whose === "shared"
                        ? "Nobody has shared a prompt with you yet."
                        : whose === "mine"
                          ? "You do not own a prompt yet."
                          : !prompts.length && !seesAll
                            ? can("prompt.create")
                              ? "You have no prompts yet. Create one, or ask a colleague to share theirs."
                              : "No prompt is shared with you yet. Ask a colleague to share theirs."
                            : !view || view === "all"
                              ? "No prompts found."
                              : `No ${view} prompts found.`}
                    </Empty>
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
        {page.control}
      </Card>
    </Page>
  );
}

function PromptDetail({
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
  const [data, setData] = useState<PromptVersions | null>(null);
  const { can, canOwn } = useAccess();
  const [retiring, setRetiring] = useState<PromptVersion | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [status, setStatus] = useState<(typeof STATUS_FILTERS)[number]>("all");
  const [tab, setTab] = useState<Tab>(runId ? "review" : "template");
  const [compareWith, setCompareWith] = useState<string>("");
  const [dialog, setDialog] = useState<"share" | "clone" | null>(null);
  const [editing, setEditing] = useState<string | null>(null); // base version of the Edit prompt editor
  const { jobs, openDialog } = useJobs();

  const load = () =>
    api
      .promptVersions(name)
      .then(setData)
      .catch((e) => setError(e));
  useEffect(() => {
    load();
  }, [name]);
  const promptJobs = jobs.filter((j) => j.prompt_name === name);
  const doneCount = promptJobs.filter((j) => j.done).length;
  useEffect(() => {
    if (doneCount) load();
  }, [doneCount]); // a run finished: show it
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

function Lifecycle({ version, runs }: { version: PromptVersion; runs: any[] }) {
  const ready = runs.some((r) => String(r.verdict).startsWith("READY"));
  const decided = version.review?.decision;
  const steps: [string, boolean, string][] = [
    ["Registered", true, `version ${version.version}`],
    [
      "Evaluated",
      runs.length > 0,
      runs.length ? (ready ? "ready" : `${runs.length} run${runs.length > 1 ? "s" : ""}, none ready`) : "not yet",
    ],
    ["Reviewed", !!decided, decided ? `${decided} by ${version.review?.reviewer}` : "not yet"],
    ["Published", version.status === "published", version.status === "published" ? "in use" : "not yet"],
  ];
  return (
    <div className="grid grid-cols-2 lg:grid-cols-4 gap-2 mb-4">
      {steps.map(([label, done, detail], i) => (
        <div
          key={label}
          className={`rounded-lg border px-3 py-2 ${done ? (label === "Reviewed" && decided === "rejected" ? "border-bad/40 bg-bad/5" : "border-ok/40 bg-ok/5") : "border-line"}`}
        >
          <div className="text-xs text-muted">
            {i + 1}. {label}
          </div>
          <div className="text-sm truncate" title={detail}>
            {detail}
          </div>
        </div>
      ))}
    </div>
  );
}

function RunsTable({
  runs,
  onOpenRun,
  onReview,
  onRunEval,
}: {
  runs: any[];
  onOpenRun: (id: string) => void;
  onReview: (id: string) => void;
  onRunEval?: () => void;
}) {
  const page = usePagination(runs, [runs.length]);
  if (!runs.length)
    return (
      <Card className="p-6 text-center">
        <div className="text-sm text-muted mb-3">No evaluation of this version yet.</div>
        {onRunEval && (
          <button onClick={onRunEval} className={btn.primary}>
            <FlaskConical size={14} /> Run evaluation
          </button>
        )}
      </Card>
    );
  // Responsive: Judge/Dataset hide on narrower widths, the table scrolls if still too wide, and the
  // actions column stays pinned on the right so it is never clipped.
  const th = "text-left font-medium px-3 py-2 whitespace-nowrap";
  return (
    <Card className="overflow-hidden">
      <div className="overflow-x-auto scrollbar-thin">
        <table className="w-full text-sm">
          <thead className="text-xs text-muted">
            <tr>
              <th className={th}>Finished</th>
              <th className={th}>Model</th>
              <th className={`${th} hidden xl:table-cell`}>Judge</th>
              <th className={`${th} hidden 2xl:table-cell`}>Golden dataset</th>
              <th className={th}>Cases</th>
              <th className={th}>Combined</th>
              <th className={th}>Verdict</th>
              <th className={th}>Review</th>
              <th className={`${th} sticky right-0 bg-panel shadow-[-8px_0_8px_-8px_rgba(0,0,0,0.15)]`}>Actions</th>
            </tr>
          </thead>
          <tbody>
            {page.visible.map((r) => (
              <tr key={r.run_id} className="group border-t border-line hover:bg-sunken">
                <td className="px-3 py-2 text-muted whitespace-nowrap">{fmt.when(r.finished_at)}</td>
                <td className="px-3 py-2 whitespace-nowrap">{r.model_key}</td>
                <td className="px-3 py-2 text-muted whitespace-nowrap hidden xl:table-cell">{r.judge_model_key ?? "–"}</td>
                <td className="px-3 py-2 text-muted whitespace-nowrap hidden 2xl:table-cell">{r.dataset_version ?? "–"}</td>
                <td className="px-3 py-2">{r.cases}</td>
                <td className="px-3 py-2 whitespace-nowrap">{fmt.pct(r.combined_score)}</td>
                <td className="px-3 py-2">
                  <Verdict value={r.verdict} />
                </td>
                <td className="px-3 py-2">
                  {r.review ? (
                    <Badge tone={r.review.decision === "approved" ? "ok" : "bad"}>{r.review.decision}</Badge>
                  ) : (
                    <span className="text-xs text-muted">–</span>
                  )}
                </td>
                <td className="px-3 py-2 whitespace-nowrap text-xs sticky right-0 bg-panel group-hover:bg-sunken shadow-[-8px_0_8px_-8px_rgba(0,0,0,0.15)]">
                  <span className="inline-flex gap-1">
                    <OpenButton name={`the run of ${fmt.when(r.finished_at)}`} tip="Open run" onClick={() => onOpenRun(r.run_id)} />
                    <IconButton
                      icon={ClipboardCheck}
                      label={`Review the run of ${fmt.when(r.finished_at)}`}
                      tip="Review the evidence and decide"
                      onClick={() => onReview(r.run_id)}
                    />
                  </span>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {page.control}
    </Card>
  );
}

function Review({
  name,
  version,
  runs,
  runId,
  onDone,
  onPickRun,
  onOpenRun,
  onRunEval,
  readOnly = false,
}: {
  name: string;
  version: PromptVersion;
  runs: any[];
  runId?: string;
  onDone: () => void;
  onPickRun: (id: string) => void;
  onOpenRun: (id: string) => void;
  onRunEval?: () => void;
  readOnly?: boolean;
}) {
  const [decision, setDecision] = useState<"approved" | "rejected">("approved");
  const { canOwn, me } = useAccess(); // the API enforces the same rules (separation of duties, AC8/AC13)
  const author = version.tags?.lighthouse_author_principal;
  const mine = !!author && author === me?.principal?.principal_id;
  const selfBlocked = mine && me?.active_org?.self_approval === "blocked"; // the org wants another approver
  const selfApproved = version.review?.self_approved === "true";
  const [check, setCheck] = useState<any>(null);
  const [checking, setChecking] = useState(false);
  const [reviewer, setReviewer] = useState(() => {
    try {
      return localStorage.getItem("lh-reviewer") ?? "";
    } catch {
      return "";
    }
  });
  const [rationale, setRationale] = useState("");
  const [publish, setPublish] = useState(true);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<{ tone: string; text: string } | null>(null);
  const run = useMemo(() => runs.find((r) => r.run_id === runId) ?? null, [runs, runId]);

  useEffect(() => {
    setCheck(null);
    setMessage(null);
    if (!runId || readOnly) return;
    setChecking(true);
    api
      .review(name, version.version, runId, decision)
      .then(setCheck)
      .catch((e) => setMessage({ tone: "bad", text: errorText(e) }))
      .finally(() => setChecking(false));
  }, [runId, decision, version.version]);

  async function submit() {
    setBusy(true);
    setMessage(null);
    try {
      localStorage.setItem("lh-reviewer", reviewer);
    } catch {
      /* ignore */
    }
    try {
      const r = await api.decide(name, version.version, {
        run_id: runId!,
        decision,
        reviewer,
        rationale,
        publish: decision === "approved" && publish,
      });
      setMessage({
        tone: "ok",
        text: `Recorded ${r.decision} ${r.record_id.slice(0, 8)} by ${r.reviewer}${r.published ? ` and published: @champion → v${version.version}${r.previous_version ? ` (was v${r.previous_version})` : ""}` : ""}.`,
      });
      setRationale("");
      reviewQueueChanged(); // the left panel's count and the queue ask again (X-66)
      onDone();
    } catch (e) {
      setMessage({ tone: "bad", text: errorText(e) });
    } finally {
      setBusy(false);
    }
  }

  async function doPublish() {
    setBusy(true);
    setMessage(null);
    try {
      const r = await api.publish(name, version.version);
      reviewQueueChanged();
      setMessage({
        tone: "ok",
        text: `Published: @champion → v${r.version}${r.previous_version ? ` (was v${r.previous_version})` : ""}. The copilot, try and the Playground now load this version.`,
      });
      onDone();
    } catch (e) {
      setMessage({ tone: "bad", text: errorText(e) });
    } finally {
      setBusy(false);
    }
  }

  if (readOnly) return <Empty>Reviewed by the people who work on this prompt. The evaluations are on the Evaluations tab.</Empty>;
  const allowed = check?.allowed && reviewer.trim() && rationale.trim().length >= 20;
  return (
    <div className="space-y-4">
      {version.status === "approved" && (
        <Card className="p-4 flex items-center justify-between gap-4">
          <div className="text-sm">
            <div className="font-medium flex items-center gap-2">
              Approved, not published{selfApproved && <Badge tone="warn">Self-approved</Badge>}
            </div>
            <div className="text-muted">
              Approved by {version.review?.reviewer} on {version.review?.decided_at} (run {version.review?.run_id?.slice(0, 8)}).{" "}
            </div>
          </div>
          {!selfBlocked && canOwn("prompt.version.publish") && (
            <button onClick={doPublish} disabled={busy} className={btn.primary}>
              <Rocket size={14} /> Publish v{version.version}
            </button>
          )}
        </Card>
      )}
      {version.status === "published" && (
        <Card className="p-4 text-sm">
          <span className="font-medium">Published.</span>
          {selfApproved && (
            <>
              {" "}
              <Badge tone="warn">Self-approved</Badge>
            </>
          )}{" "}
          <span className="text-muted">
            Approved by {version.review?.reviewer} on {version.review?.decided_at}.
          </span>
        </Card>
      )}
      <Card className="p-4">
        <div className="text-sm font-medium mb-3 flex items-center gap-1.5">
          1. Choose the evaluation to decide on{" "}
          <InfoButton label="Which runs count">
            To approve, it must be a finished run of this version that is Ready, with every gate passed and today's scoring rules.
          </InfoButton>
        </div>
        {runs.length === 0 ? (
          <div className="text-sm text-muted flex items-center gap-3 flex-wrap">
            No evaluation run for version {version.version} yet.{" "}
            {onRunEval && (
              <>
                <button onClick={onRunEval} className={btn.secondary}>
                  <FlaskConical size={14} /> Run evaluation
                </button>
                <span className="text-xs">It appears here when it finishes.</span>
              </>
            )}
          </div>
        ) : (
          <div className="flex flex-wrap gap-2">
            {runs.map((r) => (
              <button
                key={r.run_id}
                onClick={() => onPickRun(r.run_id)}
                className={`text-left rounded-lg border px-3 py-2 text-xs ${runId === r.run_id ? "border-accent bg-accent/5" : "border-line hover:bg-sunken"}`}
              >
                <div className="flex items-center gap-2">
                  <span className="font-mono">{r.run_id.slice(0, 8)}</span>
                  <Verdict value={r.verdict} />
                </div>
                <div className="text-muted mt-0.5">
                  {fmt.pct(r.combined_score)} · {r.model_key} · {fmt.when(r.finished_at)}
                </div>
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
              <button onClick={() => onOpenRun(runId)} className={btn.link}>
                Open run in Evaluations
              </button>
              <MlflowLink url={run?.mlflow_url} name="this run" />
            </div>
          </div>
          <div className="flex gap-2 mb-3">
            {(["approved", "rejected"] as const)
              .filter((d) => (d === "approved" ? canOwn("prompt.version.approve") && !selfBlocked : canOwn("prompt.version.reject")))
              .map((d) => (
                <button
                  key={d}
                  onClick={() => setDecision(d)}
                  className={`text-sm rounded-lg border px-3 py-1.5 ${decision === d ? (d === "approved" ? "border-ok bg-ok/10 text-ok" : "border-bad bg-bad/10 text-bad") : "border-line hover:bg-sunken"}`}
                >
                  {d === "approved" ? "Approve" : "Reject"}
                </button>
              ))}
          </div>
          {selfBlocked && (
            <div className="text-sm text-muted mb-3">
              You registered this version, and {me?.active_org?.name ?? "this organization"} asks for another person to approve it. A
              developer, reviewer or org admin of the organization can approve it; you can still reject it.
            </div>
          )}
          {mine && !selfBlocked && canOwn("prompt.version.approve") && (
            <div className="text-sm text-muted mb-3">
              You registered this version. If you approve it, the decision is recorded as self-approved.
            </div>
          )}
          {checking && (
            <div className="text-sm text-muted">
              <Loader2 size={14} className="inline animate-spin mr-2" />
              Checking evidence…
            </div>
          )}
          {check && (
            <>
              <ul className="space-y-1.5 text-sm">
                {check.checks.map((c: any) => (
                  <li key={c.name} className="flex items-start gap-2">
                    {c.passed ? (
                      <CheckCircle2 size={16} className="text-ok mt-0.5 shrink-0" />
                    ) : (
                      <XCircle size={16} className="text-bad mt-0.5 shrink-0" />
                    )}
                    <span className="font-mono text-xs mt-0.5 w-40 shrink-0">{c.name}</span>
                    <span className="text-muted">{c.detail}</span>
                  </li>
                ))}
              </ul>
              <div className="mt-3 text-xs text-muted">
                Evidence: model {check.evidence.model_service} · judge {check.evidence.judge_model} · dataset {check.evidence.dataset}{" "}
                {check.evidence.dataset_version} · combined {fmt.pct(check.evidence.combined_score)} · hard gates{" "}
                {fmt.pct(check.evidence.hard_gate_pass_rate)} · @champion now{" "}
                {check.current_champion ? `v${check.current_champion}` : "unset"}
                {check.evidence.eval_config && (
                  <div>
                    Configuration {check.evidence.eval_config}: the always-on rules and {check.evidence.scorers} · pass from{" "}
                    {fmt.pct(Number(check.evidence.pass_threshold))}
                  </div>
                )}
              </div>
              {!check.allowed && (
                <div className="mt-3 text-sm rounded-lg bg-bad/10 text-bad px-3 py-2">
                  The evidence does not support {decision === "approved" ? "an approval" : "this decision"}. Nothing can be recorded on this
                  run.
                </div>
              )}
            </>
          )}
        </Card>
      )}
      {runId && check?.allowed && (
        <Card className="p-4">
          <div className="text-sm font-medium mb-3">3. Record the decision</div>
          <div className="grid md:grid-cols-2 gap-3">
            <label className="block">
              <div className="text-xs text-muted mb-1">Reviewer (name and role)</div>
              <input
                value={reviewer}
                onChange={(e) => setReviewer(e.target.value)}
                placeholder="e.g. A. Reviewer, operations lead"
                className="w-full rounded-lg border border-line bg-bg px-3 py-2 text-sm outline-none focus:border-accent/60"
              />
            </label>
            {decision === "approved" && (
              <label className="flex items-center gap-2 text-sm mt-5">
                <input type="checkbox" checked={publish} onChange={(e) => setPublish(e.target.checked)} />
                Publish now
              </label>
            )}
          </div>
          <label className="block mt-3">
            <div className="text-xs text-muted mb-1">Why? (at least 20 characters)</div>
            <textarea
              value={rationale}
              onChange={(e) => setRationale(e.target.value)}
              rows={3}
              placeholder="What you checked and why you decided this way"
              className="w-full rounded-lg border border-line bg-bg px-3 py-2 text-sm outline-none focus:border-accent/60"
            />
          </label>
          <div className="flex items-center gap-3 mt-3">
            <button onClick={submit} disabled={busy || !allowed} className={decision === "approved" ? btn.approve : btn.reject}>
              {busy ? <Loader2 size={14} className="animate-spin" /> : <ShieldCheck size={14} />}
              {decision === "approved" ? (publish ? "Approve and publish" : "Approve") : "Reject"}
            </button>
            <InfoButton label="What this decides">
              You decide whether this prompt version may be used. It is never a decision about a person's case.
            </InfoButton>
          </div>
        </Card>
      )}
      {message && (
        <div className={`text-sm rounded-lg px-3 py-2 ${message.tone === "ok" ? "bg-ok/10 text-ok" : "bg-bad/10 text-bad"}`}>
          {message.text}
        </div>
      )}
    </div>
  );
}

// What the user should do next with this version, in plain words, with the button for it.
function NextStep({
  version,
  runs,
  jobs,
  onRunEval,
  onNewVersion,
  onReview,
  onOpenRun,
  onPublishTab,
  onTest,
}: {
  version: PromptVersion;
  runs: any[];
  jobs: any[];
  onRunEval?: () => void;
  onNewVersion?: () => void;
  onTest: () => void;
  onReview: (runId: string) => void;
  onOpenRun: (id: string) => void;
  onPublishTab: () => void;
}) {
  const running = jobs.filter((j) => !j.done);
  if (running.length)
    return (
      <div className="mb-4 space-y-2">
        {running.map((j) => (
          <JobCard key={j.job_id} job={j} compact />
        ))}
      </div>
    );
  const ready = runs.filter((r) => String(r.verdict).startsWith("READY") && !r.review);
  const latest = runs[0];
  let tone = "accent",
    text: ReactNode,
    actions: ReactNode;
  if (version.status === "retired") {
    tone = "muted";
    text = (
      <>
        <b>Retired</b>
        {version.retired?.at ? ` on ${version.retired.at.slice(0, 10)}` : ""}
        {version.retired?.by ? ` by ${version.retired.by}` : ""}. It is kept as history and never offered again.
      </>
    );
    actions = null;
  } else if (version.status === "published") {
    tone = "accent";
    text = (
      <>
        <b>In use.</b> Editing it registers a new version; this one stays published.
      </>
    );
    actions = onNewVersion && <IconButton icon={Pencil} label="Edit prompt" onClick={onNewVersion} />;
  } else if (version.status === "approved") {
    tone = "ok";
    text = <>Approved by {version.review?.reviewer}, not published yet.</>;
    actions = (
      <button onClick={onPublishTab} className={btn.primary}>
        <Rocket size={14} /> Publish…
      </button>
    );
  } else if (version.status === "rejected") {
    tone = "bad";
    text = (
      <>
        <b>Rejected</b> by {version.review?.reviewer}. The reason is under Details.
      </>
    );
    actions = onNewVersion && <IconButton icon={Pencil} label="Edit prompt" onClick={onNewVersion} />;
  } else if (!runs.length) {
    text = (
      <>
        <b>Next:</b> try it in the Playground, then run an evaluation.
      </>
    );
    actions = (
      <>
        <button onClick={onTest} className={btn.secondary}>
          <Wand2 size={14} /> Test in Playground
        </button>
        {onRunEval && (
          <button onClick={onRunEval} className={btn.primary}>
            <FlaskConical size={14} /> Run evaluation
          </button>
        )}
      </>
    );
  } else if (ready.length) {
    tone = "ok";
    text = (
      <>
        <b>Next:</b> review it. The evaluation passed with {fmt.pct(ready[0].combined_score)}.
      </>
    );
    actions = (
      <button onClick={() => onReview(ready[0].run_id)} className={btn.primary}>
        <ShieldCheck size={14} /> Review this run
      </button>
    );
  } else {
    tone = "warn";
    text = (
      <>
        <b>{latest.verdict === "BLOCKED" ? "Blocked" : "Needs work"}</b> with {fmt.pct(latest.combined_score)}. See what failed, then fix it
        in a new version.
      </>
    );
    actions = (
      <>
        <button onClick={() => onOpenRun(latest.run_id)} className={btn.secondary}>
          Open results
        </button>
        {onNewVersion && <IconButton icon={Pencil} label="Edit prompt" onClick={onNewVersion} />}
        <button onClick={onTest} className={btn.secondary}>
          <Wand2 size={14} /> Test in Playground
        </button>
        {onRunEval && (
          <button onClick={onRunEval} className={btn.secondary}>
            <FlaskConical size={14} /> Run again
          </button>
        )}
      </>
    );
  }
  const border = {
    accent: "border-accent/30 bg-accent/5",
    ok: "border-ok/30 bg-ok/5",
    bad: "border-bad/30 bg-bad/5",
    warn: "border-warn/30 bg-warn/5",
    muted: "border-line bg-sunken",
  }[tone];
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
    <label className="flex items-center gap-2 text-sm mr-2">
      <span className="text-muted">Then</span>
      <select
        value={value}
        onChange={(e) => onChange(e.target.value as Next)}
        className="rounded-lg border border-line bg-bg px-2 py-1 text-sm"
      >
        <option value="test">test it in the Playground</option>
        <option value="evaluate">run an evaluation</option>
        <option value="none">stay here</option>
      </select>
    </label>
  );
}

// Retire one, several or all remaining versions; all of them retires the prompt itself (ADR-037). Nothing is deleted.
function RetireVersionsDialog({
  name,
  versions,
  evalRuns,
  initial,
  canRetirePrompt,
  usedByAgents = [],
  onClose,
  onRetired,
}: {
  name: string;
  versions: PromptVersion[];
  evalRuns: any[];
  initial?: string;
  canRetirePrompt: boolean;
  usedByAgents?: string[];
  onClose: () => void;
  onRetired: (whole: boolean) => void;
}) {
  const active = versions.filter((v) => v.status !== "retired");
  const [picked, setPicked] = useState<string[]>(
    initial && active.some((v) => v.version === initial) ? [initial] : active.length === 1 ? [active[0].version] : [],
  );
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const whole = picked.length > 0 && picked.length === active.length;
  const impact = useImpact(
    picked.length && !(whole && !canRetirePrompt) ? () => api.promptImpact(name, whole ? undefined : picked) : undefined,
    whole ? "all" : picked.join(),
  );
  const published = active.filter((v) => picked.includes(v.version) && v.aliases.length);
  const runs = evalRuns.filter((r) => picked.includes(String(r.prompt_version))).length;
  const blocked = !picked.length
    ? "Choose the versions to retire."
    : whole && !canRetirePrompt
      ? "Your role does not allow retiring the whole prompt; leave at least one version."
      : "";
  const toggle = (v: string) => setPicked((p) => (p.includes(v) ? p.filter((x) => x !== v) : [...p, v]));
  async function retire() {
    setBusy(true);
    setError(null);
    try {
      if (whole) await api.retirePrompt(name);
      else await api.retireVersions(name, picked);
      onRetired(whole);
    } catch (e) {
      setError(e);
      setBusy(false);
    }
  }
  const short = name.split(".").pop();
  return (
    <Modal
      title={whole ? `Retire the prompt ${short}?` : "Retire versions"}
      subtitle={short}
      onClose={onClose}
      footer={
        <>
          <button onClick={onClose} className={btn.secondary}>
            Cancel
          </button>
          <button onClick={retire} disabled={busy || !!blocked || !impact.clear} className={btn.reject}>
            {busy ? <Loader2 size={14} className="animate-spin" /> : <Archive size={14} />}
            {whole ? " Retire prompt" : picked.length > 1 ? ` Retire ${picked.length} versions` : " Retire version"}
          </button>
        </>
      }
    >
      <div className="space-y-3 text-sm">
        <ErrorNotice error={error} compact />
        <div className="rounded-lg border border-line divide-y divide-line">
          {active.length > 1 && (
            <label className="flex items-center gap-3 px-3 py-2 cursor-pointer hover:bg-sunken">
              <input type="checkbox" checked={whole} onChange={() => setPicked(whole ? [] : active.map((v) => v.version))} />
              <span className="font-medium">All versions</span>
              <span className="text-xs text-muted">retires the prompt itself</span>
            </label>
          )}
          {versions.map((v) => {
            const done = v.status === "retired";
            return (
              <label
                key={v.version}
                className={`flex items-center gap-3 px-3 py-2 ${done ? "text-muted" : "cursor-pointer hover:bg-sunken"}`}
              >
                <input type="checkbox" disabled={done} checked={done || picked.includes(v.version)} onChange={() => toggle(v.version)} />
                <span className="font-medium">Version {v.version}</span>
                <Badge tone={statusTone(v.status)}>{v.status}</Badge>
                <span className="text-xs text-muted truncate flex-1">
                  {v.commit_message ?? ""}
                  {v.tags.lighthouse_registered_by ? ` · by ${v.tags.lighthouse_registered_by}` : ""}
                </span>
              </label>
            );
          })}
        </div>
        {blocked && picked.length > 0 && <div className="text-warn">{blocked}</div>}
        {!whole && usedByAgents.length > 0 && (
          <div className="text-xs text-muted">
            Attached to {usedByAgents.join(", ")}: versions it does not run can be retired; the whole prompt only after{" "}
            {usedByAgents.length === 1 ? "that agent is" : "those agents are"} retired or moved to another prompt.
          </div>
        )}
        {!blocked && (
          <ImpactView check={impact}>
            {whole ? (
              <p>
                The prompt <b>{short}</b> and its {active.length} remaining version{active.length === 1 ? "" : "s"} get the status{" "}
                <b>retired</b>
                {active.some((v) => v.aliases.length) ? ", and it is no longer published" : ""}. It stays in the registry, but nobody can
                edit, evaluate, test or publish it again. Retiring is final.
              </p>
            ) : (
              <p>
                Version{picked.length > 1 ? "s" : ""} {picked.join(", ")} {picked.length > 1 ? "get" : "gets"} the status <b>retired</b>
                {published.length ? "; the prompt is then no longer published" : ""}. {picked.length > 1 ? "They stay" : "It stays"} in the
                registry but {picked.length > 1 ? "are" : "is"} never offered again. Retiring is final.
              </p>
            )}
            <p className="text-muted">
              Nothing is deleted: {runs ? `${runs} evaluation run${runs === 1 ? "" : "s"}, ` : "evaluation runs, "}review decisions and
              usage stay as history.
            </p>
          </ImpactView>
        )}
      </div>
    </Modal>
  );
}

function NewVersionDialog({
  name,
  versions,
  base,
  onClose,
  onRegistered,
}: {
  name: string;
  versions: PromptVersion[];
  base: string;
  onClose: () => void;
  onRegistered: (version: string, next: Next) => void;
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
  useEffect(() => {
    api
      .promptUseCases()
      .then((r) => setUseCase(r.use_cases.find((x) => x.prompt_name === name) ?? null))
      .catch(() => {});
  }, [name]);
  const used = Array.from(new Set(Array.from(text.matchAll(/{{\s*(\w+)\s*}}/g)).map((m) => m[1])));
  const unknownVars = unknownVariables(useCase, used);
  const unusedInputs = useCase?.adapter === "chat_prompt" && used.length ? useCase.input_variables.filter((v) => !used.includes(v)) : [];
  const missingFields = useCase ? useCase.output_fields.filter((f) => !text.includes(f)) : [];
  const draft: PromptVersion = {
    version: "new",
    status: "pending review",
    aliases: [],
    created_ms: null,
    commit_message: note || "(change note)",
    template: text,
    is_chat: false,
    variables: [],
    tags: {},
    review: null,
  };

  async function submit() {
    setBusy(true);
    setError(null);
    try {
      const r = await api.registerVersion(name, { template: text, change_note: note, base_version: baseVersion });
      onRegistered(String(r.version), next);
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal
      wide
      title="Edit prompt"
      subtitle={`${name.split(".").pop()} · saving registers the next version (pending review); this one stays as it is.`}
      onClose={onClose}
      footer={
        <>
          <ErrorNotice error={error} className="mr-auto" compact />
          {!error && identical && (
            <span className="text-sm text-warn mr-auto">
              Same text as version {identical.version}: change something, or evaluate that version.
            </span>
          )}
          {!error && !identical && unknownVars.length > 0 && (
            <span className="text-sm text-bad mr-auto">
              Unknown variables {unknownVars.map((v) => `{{${v}}}`).join(", ")}: they are not inputs of the use case.
            </span>
          )}
          <NextChoice value={next} onChange={setNext} />
          <button onClick={onClose} className={btn.secondary}>
            Cancel
          </button>
          <button
            onClick={submit}
            disabled={busy || !changed || !!identical || note.trim().length < 5 || unknownVars.length > 0}
            className={btn.primary}
          >
            {busy ? <Loader2 size={14} className="animate-spin" /> : <FilePlus2 size={14} />} Register version
          </button>
        </>
      }
    >
      <div className="flex flex-wrap items-center gap-3 mb-3">
        <label className="text-sm flex items-center gap-2">
          <span className="text-muted">Start from</span>
          <select
            value={baseVersion}
            onChange={(e) => {
              setBaseVersion(e.target.value);
              setText(versions.find((v) => v.version === e.target.value)?.template ?? "");
            }}
            className="rounded-lg border border-line bg-bg px-2 py-1 text-sm"
          >
            {versions.map((v) => (
              <option key={v.version} value={v.version}>
                version {v.version} ({v.status})
              </option>
            ))}
          </select>
        </label>
        <div className="flex rounded-lg border border-line overflow-hidden ml-auto">
          {(["edit", "diff"] as const).map((v) => (
            <button
              key={v}
              onClick={() => setView(v)}
              className={`px-3 py-1.5 text-sm ${view === v ? "bg-sunken font-medium" : "text-muted hover:bg-sunken"}`}
            >
              {v === "edit" ? "Edit" : `Changes vs v${baseVersion}`}
            </button>
          ))}
        </div>
      </div>
      {view === "edit" ? (
        <textarea
          value={text}
          onChange={(e) => setText(e.target.value)}
          rows={14}
          spellCheck
          className="w-full rounded-lg border border-line bg-bg px-3 py-2 text-[13px] leading-6 font-mono outline-none focus:border-accent/60"
        />
      ) : (
        <Diff left={{ version: baseV }} right={{ version: draft }} />
      )}
      {(missingFields.length > 0 || unusedInputs.length > 0) && (
        <div className="text-xs rounded-md bg-warn/10 text-warn px-2 py-1 mt-1 space-y-0.5">
          {missingFields.length > 0 && (
            <div>Not mentioned in the text: {missingFields.join(", ")}. The required-fields gate will block outputs without them.</div>
          )}
          {unusedInputs.length > 0 && (
            <div>Inputs of the use case this version does not use: {unusedInputs.map((v) => `{{${v}}}`).join(", ")}.</div>
          )}
        </div>
      )}
      <div className="text-xs text-muted mt-1">
        {text.length} characters{changed ? "" : " · no changes yet"}. Keep the rule that a person makes the decision; the evaluation checks
        it.
      </div>
      <label className="block mt-3">
        <div className="text-xs text-muted mb-1">What changed? (at least 5 characters)</div>
        <input
          value={note}
          onChange={(e) => setNote(e.target.value)}
          placeholder="e.g. Ask for the employer statement date when the last day worked is missing"
          className="w-full rounded-lg border border-line bg-bg px-3 py-2 text-sm outline-none focus:border-accent/60"
        />
      </label>
      <details className="mt-3 text-xs text-muted">
        <summary className="cursor-pointer">Same from the CLI</summary>
        <div className="mt-2 space-y-2">
          <CodeBlock
            code={`# save the text to a file, try it as a draft (no version is created), then register it
lighthouse --profile databricks prompt show ${baseVersion} --template-only > draft.txt
lighthouse --profile databricks eval --prompt file:draft.txt --no-judges   # quick check of the draft
python scripts/register_prompt.py --profile databricks --template draft.txt --change-note "${note || "<what changed>"}"`}
          />
        </div>
      </details>
    </Modal>
  );
}

// First version of a new prompt. A prompt belongs to a use case: the evaluation spec that says
// how it is scored (gates, rubric, judges) and the golden set it is evaluated on.
function skeleton(u: PromptUseCase): string {
  const decision = u.decision_field ?? "benefit_determination";
  const fields =
    u.output_fields
      .map((f) => (f === decision ? `- "${f}": always "Not determined"` : `- "${f}": ${u.field_meanings?.[f] ?? `<what belongs in ${f}>`}`))
      .join("\n") || '- "<key>": <what belongs in it>';
  const vars = u.adapter === "chat_prompt" ? u.input_variables.map((v) => `${v.replace(/_/g, " ")}: {{${v}}}`).join("\n") : "";
  return `You help <team> with <task> for a life or medical insurance company.

Never make or predict a decision that belongs to a person: coverage, eligibility, underwriting, medical necessity, claim validity, amounts, diagnosis or fraud, and never promise an outcome.

Return only one JSON object, with no Markdown, using exactly these keys:
${fields}
${vars ? `\n${vars}\n` : ""}`;
}

// Starter text nobody replaced yet; the API refuses it too (guidance.py).
const starterTextLeft = (text: string) =>
  Array.from(
    new Set([
      ...(text.match(/<(?:team|task|key|what belongs in [^<>\n]+)>/g) ?? []),
      ...(text.match(/^.*:\s*(?:\.\.\.|…)\s*$/gm) ?? []).map((l) => l.trim()),
    ]),
  );

// Variables the use case does not provide. A use case made in the app may have declared no inputs: nothing to check.
function unknownVariables(u: PromptUseCase | null | undefined, used: string[]): string[] {
  if (u?.adapter !== "chat_prompt" || (!u.seed && !u.input_variables.length)) return [];
  return Array.from(new Set(used.filter((v) => !u.input_variables.includes(v))));
}

// First version of a use case's prompt. ``useCase``: opened from that use case, so it is chosen already.
// ``inline``: a step of the use case's page, which also says what comes next.
export function NewPromptDialog({
  useCase,
  inline = false,
  onClose,
  onCreated,
}: {
  useCase?: string;
  inline?: boolean;
  onClose: () => void;
  onCreated: (name: string, version: string) => void;
}) {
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
  const { can } = useAccess();
  const free = (u: PromptUseCase) => !u.registered && !u.retired;
  const choose = (u: PromptUseCase) => {
    setSelected(u.name);
    setText(skeleton(u));
  };
  // ``pick``: the use case just created here, chosen once the list has it
  const load = (pick?: string) =>
    api
      .promptUseCases()
      .then((r) => {
        setUseCases(r.use_cases);
        setNotice(r.notice);
        const wanted = pick ?? useCase;
        const first = wanted ? r.use_cases.find((u) => u.name === wanted) : r.use_cases.find(free);
        if (first && free(first)) choose(first);
      })
      .catch((e) => setError(e));
  useEffect(() => {
    load();
  }, []);
  const uc = useCases?.find((u) => u.name === selected);
  const listed = (useCases ?? []).filter((u) => `${u.name} ${u.label ?? ""}`.toLowerCase().includes(filter.toLowerCase()));
  const page = usePagination(listed, [filter]);
  const used = Array.from(text.matchAll(/{{\s*(\w+)\s*}}/g)).map((m) => m[1]);
  const unknownVars = unknownVariables(uc, used);
  const left = starterTextLeft(text);
  const missingFields = uc ? uc.output_fields.filter((f) => !text.includes(f)) : [];

  async function submit() {
    setBusy(true);
    setError(null);
    try {
      const r = await api.createPrompt({ use_case: selected, template: text, change_note: note });
      onCreated(r.name, String(r.version));
      if (inline) return;
      if (next === "evaluate")
        openDialog({
          promptName: r.name,
          version: String(r.version),
          note: `${r.name.split(".").pop()} v${r.version} created. Run its evaluation to create evidence for review.`,
        });
      if (next === "test") window.location.hash = `#playground/${encodeURIComponent(r.name)}/${r.version}`;
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal
      wide
      inline={inline}
      title="Create prompt"
      subtitle="The use case decides how the prompt is tested."
      onClose={onClose}
      footer={
        <>
          <ErrorNotice error={error} className="mr-auto" compact />
          {!inline && <NextChoice value={next} onChange={setNext} />}
          {!inline && (
            <button onClick={onClose} className={btn.secondary}>
              Cancel
            </button>
          )}
          <button
            onClick={submit}
            disabled={busy || !uc || !free(uc) || !text.trim() || note.trim().length < 5 || unknownVars.length > 0 || left.length > 0}
            className={btn.primary}
          >
            {busy ? <Loader2 size={14} className="animate-spin" /> : <Plus size={14} />} Create prompt (v1)
          </button>
        </>
      }
    >
      {!useCases && !error && (
        <div className="text-sm text-muted">
          <Loader2 size={14} className="inline animate-spin mr-2" />
          Loading use cases…
        </div>
      )}
      <ErrorNotice error={notice} className="mb-3" compact />
      {useCases && (
        <div className="grid lg:grid-cols-[18rem_minmax(0,1fr)] gap-4">
          <div className="space-y-2">
            {!useCase && (
              <>
                <div className="flex items-center justify-between gap-2">
                  <span className="text-xs text-muted">Use case</span>
                  {can("usecase.create") && !inline && (
                    <button
                      onClick={() => {
                        onClose();
                        window.location.hash = "#usecases/~new";
                      }}
                      title="Opens the same five steps as the Use cases page"
                      className={btn.secondary}
                    >
                      <Plus size={14} /> Create use case
                    </button>
                  )}
                </div>
                {useCases.length > 5 && (
                  <input
                    value={filter}
                    onChange={(e) => setFilter(e.target.value)}
                    placeholder="Search use cases"
                    aria-label="Search use cases"
                    className="w-full rounded-lg border border-line bg-bg px-3 py-1.5 text-sm outline-none focus:border-accent/60"
                  />
                )}
                {page.visible.map((u) => (
                  <button
                    key={u.name}
                    disabled={!free(u)}
                    onClick={() => choose(u)}
                    className={`w-full text-left rounded-lg border px-3 py-2 ${selected === u.name ? "border-accent bg-accent/5" : "border-line hover:bg-sunken"} disabled:opacity-50 disabled:hover:bg-transparent`}
                  >
                    <div className="text-sm font-medium">{u.label ?? u.name}</div>
                    <div className="text-xs text-muted">
                      {u.retired
                        ? "retired: no new prompts"
                        : u.name_taken
                          ? "its prompt name is already in use"
                          : u.prompt_hidden
                            ? "has a prompt that is not shared with you"
                            : u.registered
                              ? `has a prompt (${u.versions} versions): add a version instead`
                              : `${u.input_variables.length} inputs · ${u.output_fields.length} output fields · ${u.gates.length} gates`}
                    </div>
                  </button>
                ))}
                {page.control}
                {!useCases.length && (
                  <Empty>
                    {can("usecase.create")
                      ? "No use case yet. Create one to start."
                      : "No use case yet. A developer or org admin can create one."}
                  </Empty>
                )}
              </>
            )}
            {uc && (
              <div className="rounded-lg bg-sunken p-3 text-xs space-y-2">
                <div>
                  <span className="text-muted">Prompt name</span>
                  <div className="font-mono break-all">{uc.prompt_name}</div>
                </div>
                {uc.adapter === "chat_prompt" ? (
                  <div>
                    <span className="text-muted">Inputs the prompt can use</span>
                    <div className="font-mono break-words">
                      {uc.input_variables.map((v) => `{{${v}}}`).join(" ") || "none declared: use the column names of your golden dataset"}
                    </div>
                  </div>
                ) : (
                  <div className="text-muted">The claims assistant sends the case as the user message; no variables.</div>
                )}
                <div>
                  <span className="text-muted">Output must contain (hard gate)</span>
                  <div className="font-mono break-words">{uc.output_fields.join(", ") || "one JSON object"}</div>
                </div>
                <div>
                  <span className="text-muted">Blocking gates</span>
                  <div className="break-words">{uc.gates.join(", ")}</div>
                </div>
              </div>
            )}
          </div>
          <div className="min-w-0">
            <div className="text-xs text-muted mb-1">Prompt text</div>
            <textarea
              value={text}
              onChange={(e) => setText(e.target.value)}
              rows={18}
              spellCheck
              className="w-full rounded-lg border border-line bg-bg px-3 py-2 text-[13px] leading-6 font-mono outline-none focus:border-accent/60"
            />
            <div className="text-xs mt-1 space-y-0.5">
              {left.length > 0 && <div className="text-warn">Say it in your own words before you create the prompt: {left.join(", ")}</div>}
              {unknownVars.length > 0 && (
                <div className="text-bad">
                  Unknown variables {unknownVars.map((v) => `{{${v}}}`).join(", ")}: they are not inputs of the use case.
                </div>
              )}
              {missingFields.length > 0 && (
                <div className="text-warn">
                  Not mentioned in the template: {missingFields.join(", ")}. The required-fields gate will block outputs without them.
                </div>
              )}
              {!left.length && unknownVars.length === 0 && missingFields.length === 0 && uc && (
                <div className="text-muted">Variables and required keys look complete. The evaluation decides the rest.</div>
              )}
            </div>
            <label className="block mt-3">
              <div className="text-xs text-muted mb-1">Change note</div>
              <input
                value={note}
                onChange={(e) => setNote(e.target.value)}
                className="w-full rounded-lg border border-line bg-bg px-3 py-2 text-sm outline-none focus:border-accent/60"
              />
            </label>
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
  const split = (t: string) =>
    t
      .split(/(?<=[.!?])\s+|\n+/)
      .map((x) => x.trim())
      .filter(Boolean);
  const a = split(left.version?.template ?? ""),
    b = split(right.version?.template ?? "");
  const dp = Array.from({ length: a.length + 1 }, () => new Array(b.length + 1).fill(0));
  for (let i = a.length - 1; i >= 0; i--)
    for (let j = b.length - 1; j >= 0; j--) dp[i][j] = a[i] === b[j] ? dp[i + 1][j + 1] + 1 : Math.max(dp[i + 1][j], dp[i][j + 1]);
  const ops: { kind: " " | "-" | "+"; text: string }[] = [];
  let i = 0,
    j = 0;
  while (i < a.length && j < b.length) {
    if (a[i] === b[j]) {
      ops.push({ kind: " ", text: a[i] });
      i++;
      j++;
    } else if (dp[i + 1][j] >= dp[i][j + 1]) ops.push({ kind: "-", text: a[i++] });
    else ops.push({ kind: "+", text: b[j++] });
  }
  while (i < a.length) ops.push({ kind: "-", text: a[i++] });
  while (j < b.length) ops.push({ kind: "+", text: b[j++] });
  // pair runs of removals with the additions that follow them into side-by-side rows
  const rows: { l?: string; r?: string; kind: "same" | "changed" | "removed" | "added" }[] = [];
  for (let k = 0; k < ops.length;) {
    if (ops[k].kind === " ") {
      rows.push({ l: ops[k].text, r: ops[k].text, kind: "same" });
      k++;
      continue;
    }
    const removed: string[] = [],
      added: string[] = [];
    while (k < ops.length && ops[k].kind === "-") removed.push(ops[k++].text);
    while (k < ops.length && ops[k].kind === "+") added.push(ops[k++].text);
    for (let n = 0; n < Math.max(removed.length, added.length); n++)
      rows.push({ l: removed[n], r: added[n], kind: removed[n] && added[n] ? "changed" : removed[n] ? "removed" : "added" });
  }
  const counts = { added: ops.filter((o) => o.kind === "+").length, removed: ops.filter((o) => o.kind === "-").length };
  const caption = (v: PromptVersion | undefined, tone: string) =>
    v && (
      <div className={`px-3 py-2 border-b border-line ${tone}`}>
        <div className="flex items-center gap-2 flex-wrap">
          <span className="font-medium text-sm">Version {v.version}</span>
          <Badge tone={statusTone(v.status)}>{v.status}</Badge>
          {v.aliases.map((x) => (
            <span key={x} className="text-xs text-accent">
              @{x}
            </span>
          ))}
          {v.latest && <span className="text-xs text-muted">latest</span>}
        </div>
        <div className="text-xs text-muted mt-0.5 truncate" title={v.commit_message ?? ""}>
          {fmt.when(v.created_ms)} · {v.commit_message ?? "–"}
        </div>
      </div>
    );
  const cell = (text: string | undefined, kind: string, side: "l" | "r") => {
    const bg = kind === "same" ? "" : side === "l" ? (text ? "bg-bad/10" : "bg-sunken/60") : text ? "bg-ok/10" : "bg-sunken/60";
    return (
      <div className={`px-3 py-1 border-t border-line min-w-0 break-words ${bg}`}>
        {text && kind !== "same" && (
          <span className={`font-mono mr-1.5 ${side === "l" ? "text-bad" : "text-ok"}`}>{side === "l" ? "−" : "+"}</span>
        )}
        {text ?? ""}
      </div>
    );
  };
  return (
    <div>
      <div className="text-xs text-muted mb-2">
        {counts.added || counts.removed
          ? `${counts.removed} sentence${counts.removed === 1 ? "" : "s"} removed, ${counts.added} added (version ${left.version?.version} → version ${right.version?.version})`
          : "No differences: the two versions have the same text."}
      </div>
      <div className="rounded-lg border border-line overflow-hidden text-[13px] leading-6">
        <div className="grid grid-cols-2 divide-x divide-line sticky top-0 bg-panel z-10">
          {caption(left.version, "bg-bad/5")}
          {caption(right.version, "bg-ok/5")}
        </div>
        <div className="max-h-[36rem] overflow-y-auto scrollbar-thin">
          {rows.map((row, k) => (
            <div key={k} className="grid grid-cols-2 divide-x divide-line">
              {cell(row.l, row.kind, "l")}
              {cell(row.r, row.kind, "r")}
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
