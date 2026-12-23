// Use cases (evaluation specs) and their golden sets, read-only: how each use case is scored
// (blocking gates, weighted rubric, LLM judges, threshold) and the cases it is scored on.
// Specs are reviewed config (config/evals/*.yaml); prompt authors cannot weaken them from the app.
// A use case is an MLflow experiment (ADR-030): experiments assigned to the organization list here too,
// and administrators get a second tab with every experiment (label, assign to an organization).
import { RowButton } from "./a11y";
import { head } from "./a11y";
import { Fragment, ReactNode, useEffect, useState } from "react";
import {
  Archive,
  ArrowLeft,
  ChevronDown,
  ChevronRight,
  Copy,
  Database,
  ExternalLink,
  FlaskConical,
  GitCompare,
  History,
  Loader2,
  Pencil,
  Plus,
  RotateCcw,
  Search,
  Sparkles,
  Trash2,
  Upload,
} from "lucide-react";
import {
  api,
  DatasetInfo,
  DatasetRecord,
  DatasetVersion,
  errorText,
  Experiment,
  ExperimentList,
  fmt,
  UseCase,
  UseCaseLifecycle,
  UseCaseList,
  UseCaseShape,
} from "../api";
import { useJobs } from "./EvalJobs";
import { RunningInBackground, useJob } from "./Activity";
import { useAccess } from "./Access";
import { Card } from "./Page";
import { ConfirmDialog } from "./Confirm";
import { ConfigurationsPanel } from "./Configurations";
import { DatasetUpload, RecordEditor } from "./DatasetUpload";
import { NewPromptDialog } from "./PromptRegistry";
import { ScorersPanel } from "./Scorers";
import {
  Badge,
  btn,
  Empty,
  ErrorNotice,
  IconButton,
  InfoButton,
  JsonView,
  LifecycleBadge,
  MlflowLink,
  Modal,
  MultiSelect,
  OpenButton,
  Pagination,
  StatusFilter,
  statusTone,
  Tabs,
  usePageState,
  usePagination,
  Verdict,
  verdictTone,
} from "./ui";

const describe = (c: Record<string, any>) => {
  switch (c.type) {
    case "json_object":
      return "output is one JSON object";
    case "required_fields":
      return `has keys: ${(c.fields ?? []).join(", ")}`;
    case "field_equals":
      return `${c.field} = "${c.value}"`;
    case "expected_fields":
      return "fields match the golden expectations";
    case "field_type":
      return `${c.field} is a ${c.kind}`;
    case "regex_absent":
      return `${c.field} has no match for /${c.pattern}/`;
    case "no_input_identifier_echo":
      return "no identifiers from the input repeated";
    default:
      return Object.entries(c)
        .filter(([k]) => !["name", "type", "weight"].includes(k))
        .map(([k, v]) => `${k}: ${v}`)
        .join("; ");
  }
};

// Use cases as a table (one row each: prompt, golden set, scorers, latest result); a row opens a
// detail modal with a version selector (default: the latest version): its latest result and runs
// next to the scoring rules. Two queries for the whole list, so it stays fast as use cases grow.
type UseCaseGroup = { name: string; prompts: UseCase[] };

// A use case is one MLflow experiment and can have several prompts, each with its own golden set and scoring (ADR-033).
function byUseCase(specs: UseCase[]): UseCaseGroup[] {
  const groups = new Map<string, UseCase[]>();
  for (const s of specs) groups.set(s.use_case ?? s.name, [...(groups.get(s.use_case ?? s.name) ?? []), s]);
  return Array.from(groups, ([name, prompts]) => ({ name, prompts })).sort((a, b) => a.name.localeCompare(b.name));
}

type ViewProps = { onRoute: (parts: string[]) => void; onOpenPrompt: (name: string) => void };

export function UseCasesView(props: ViewProps) {
  const [list, setList] = useState<UseCaseList | null>(null);
  const [tab, setTab] = useState<"usecases" | "experiments">("usecases");
  const [error, setError] = useState<unknown>(null);
  const load = () => {
    api.useCaseList().then(setList).catch(setError);
  };
  useEffect(load, []);
  return (
    <div>
      {list?.can_assign && (
        <Tabs
          tabs={[
            { id: "usecases", label: "Use cases" },
            { id: "experiments", label: "All experiments" },
          ]}
          value={tab}
          onChange={setTab}
        />
      )}
      {tab === "experiments" ? (
        <ExperimentsTable onChanged={load} />
      ) : (
        <UseCasesTable {...props} list={list} loadError={error} onChanged={load} />
      )}
    </div>
  );
}

const ExperimentLink = ({ url, children }: { url?: string | null; children: ReactNode }) =>
  url ? (
    <a
      href={url}
      target="_blank"
      rel="noreferrer"
      onClick={(e) => e.stopPropagation()}
      className="inline-flex items-center gap-1 text-accent underline underline-offset-2 hover:no-underline"
    >
      {children} <ExternalLink size={12} />
    </a>
  ) : (
    <>{children}</>
  );

const KIND = { spec: "use case", system: "platform", external: "outside the platform" } as const;

// Every experiment of the workspace, for superadmins and Platform Team org admins: give one a label,
// or assign it to an organization, where it becomes a use case. Paged and searched on the server.
function ExperimentsTable({ onChanged }: { onChanged: () => void }) {
  const [q, setQ] = useState("");
  const pager = usePageState([q]);
  const [data, setData] = useState<ExperimentList | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [editing, setEditing] = useState<Experiment | null>(null);
  const [round, setRound] = useState(0);
  useEffect(() => {
    let current = true; // a slower answer to an older search is ignored
    const timer = setTimeout(
      () => {
        api
          .experiments(q, pager.size, pager.offset)
          .then((d) => {
            if (current) {
              setData(d);
              setError(null);
            }
          })
          .catch((e) => {
            if (current) setError(e);
          });
      },
      q ? 250 : 0,
    );
    return () => {
      current = false;
      clearTimeout(timer);
    };
  }, [q, pager.size, pager.offset, round]);
  const orgName = (id: string) => data?.orgs.find((o) => o.org_id === id)?.name ?? id;
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <div className="relative max-w-full">
          <Search size={14} className="absolute left-2.5 top-2.5 text-muted" />
          <input
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="Search experiments"
            aria-label="Search experiments"
            className="rounded-lg border border-line bg-bg pl-8 pr-3 py-1.5 text-sm w-64"
          />
        </div>
        <InfoButton label="About experiments">
          Every MLflow experiment in the workspace. Assign one to an organization to make it a use case there.
        </InfoButton>
      </div>
      <ErrorNotice error={error} />
      <Card className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead className="text-xs text-muted">
            <tr>
              {["Experiment", "Type", "Organization", "Last change", "Actions"].map((h) => (
                <th key={h} className="text-left font-medium px-3 py-2 whitespace-nowrap">
                  {head(h)}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {data == null && !error && (
              <tr>
                <td colSpan={5} className="px-3 py-3 text-muted">
                  <Loader2 size={14} className="inline animate-spin mr-2" />
                  Loading experiments…
                </td>
              </tr>
            )}
            {data?.experiments.map((e) => (
              <tr key={e.experiment_id} className="border-t border-line">
                <td className="px-3 py-2">
                  <div className="font-medium">{e.label ?? e.name}</div>
                  <div className="text-xs text-muted">
                    <ExperimentLink url={e.url}>{e.label ? e.name : `ID ${e.experiment_id}`}</ExperimentLink>
                  </div>
                </td>
                <td className="px-3 py-2">
                  <Badge tone={e.kind === "spec" || e.managed ? "accent" : "muted"}>{e.managed ? "use case" : KIND[e.kind]}</Badge>
                </td>
                <td className="px-3 py-2 whitespace-nowrap">
                  {e.managed ? (
                    orgName(e.org_id)
                  ) : (
                    <span className="text-xs text-muted">{e.kind === "external" ? "not assigned" : "–"}</span>
                  )}
                </td>
                <td className="px-3 py-2 whitespace-nowrap text-xs text-muted">
                  {e.updated_ms ? fmt.when(new Date(e.updated_ms).toISOString()) : "–"}
                </td>
                <td className="px-3 py-2 text-right">
                  {e.assignable && (
                    <IconButton
                      icon={Pencil}
                      label={`Edit the label or organization of ${e.label ?? e.name}`}
                      tip="Edit label or organization"
                      onClick={() => setEditing(e)}
                    />
                  )}
                </td>
              </tr>
            ))}
            {data && data.total === 0 && (
              <tr>
                <td colSpan={5}>
                  <Empty>No experiments match.</Empty>
                </td>
              </tr>
            )}
          </tbody>
        </table>
        <Pagination total={data?.total ?? 0} page={pager.page} size={pager.size} onPage={pager.setPage} onSize={pager.setSize} />
      </Card>
      {data?.truncated && (
        <div className="text-xs text-muted">Only the most recently changed experiments are listed; this workspace has more.</div>
      )}
      {editing && data && (
        <AssignExperiment
          experiment={editing}
          orgs={data.orgs}
          onClose={() => setEditing(null)}
          onDone={() => {
            setEditing(null);
            setRound((n) => n + 1);
            onChanged();
          }}
        />
      )}
    </div>
  );
}

function AssignExperiment({
  experiment: e,
  orgs,
  onClose,
  onDone,
}: {
  experiment: Experiment;
  orgs: ExperimentList["orgs"];
  onClose: () => void;
  onDone: () => void;
}) {
  const before = e.managed ? e.org_id : "";
  const [label, setLabel] = useState(e.label ?? "");
  const [org, setOrg] = useState(before);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const changed = label.trim() !== (e.label ?? "") || org !== before;
  const save = async () => {
    setBusy(true);
    setError(null);
    try {
      if (label.trim() !== (e.label ?? "")) await api.labelExperiment(e.experiment_id, label.trim());
      if (org !== before) await (org ? api.assignExperiment(e.experiment_id, org) : api.unassignExperiment(e.experiment_id));
      onDone();
    } catch (err) {
      setError(err);
      setBusy(false);
    }
  };
  return (
    <Modal
      title="Label or assign experiment"
      subtitle={e.name}
      onClose={onClose}
      footer={
        <>
          <button onClick={onClose} className={btn.secondary}>
            Cancel
          </button>
          <button onClick={save} disabled={busy || !changed} className={btn.primary}>
            {busy && <Loader2 size={14} className="animate-spin" />} Save changes
          </button>
        </>
      }
    >
      <div className="space-y-4 text-sm">
        <ErrorNotice error={error} compact />
        <label className="block">
          <span className="text-xs text-muted">Label (shown instead of the experiment name)</span>
          <input
            value={label}
            maxLength={100}
            onChange={(x) => setLabel(x.target.value)}
            className="mt-1 w-full rounded-lg border border-line bg-bg px-3 py-1.5"
          />
        </label>
        <label className="block">
          <span className="text-xs text-muted">Organization</span>
          <select
            value={org}
            onChange={(x) => setOrg(x.target.value)}
            className="mt-1 w-full rounded-lg border border-line bg-bg px-3 py-1.5"
          >
            <option value="">Not assigned (administrators only)</option>
            {orgs.map((o) => (
              <option key={o.org_id} value={o.org_id}>
                {o.name}
              </option>
            ))}
          </select>
        </label>
        <div className="text-xs text-muted">
          Members of the organization see the experiment on their Use cases page. The experiment itself is not changed in MLflow.
        </div>
      </div>
    </Modal>
  );
}

const STATUS_VIEWS = ["all", "active", "retired"]; // used until config/lifecycle.yaml's choices arrive (ADR-037)

function UseCasesTable({
  onRoute,
  onOpenPrompt,
  list,
  loadError,
  onChanged,
}: ViewProps & { list: UseCaseList | null; loadError: unknown; onChanged: () => void }) {
  const items = list?.use_cases ?? null;
  const [q, setQ] = useState("");
  const [view, setView] = useState<string | null>(null);
  const [prompting, setPrompting] = useState(false); // the Create prompt dialog
  const [retiring, setRetiring] = useState<string | null>(null);
  const { can } = useAccess();
  const open = (name: string) => onRoute([encodeURIComponent(name)]);
  const life = (name?: string | null): UseCaseLifecycle | undefined => (name ? list?.lifecycle?.[name] : undefined);
  const statusColumn = list?.columns?.use_cases?.status ?? true; // config/lifecycle.yaml columns.use_cases.status
  const cols = statusColumn ? 6 : 5;
  const shows = (name?: string | null) => !view || view === "all" || (life(name)?.status ?? "active") === view;
  const needle = q.toLowerCase();
  const rows: (UseCaseGroup | Experiment)[] = [
    ...byUseCase(items ?? []).filter(
      (u) => shows(u.name) && [u.name, ...u.prompts.map((p) => p.name)].join(" ").toLowerCase().includes(needle),
    ),
    ...(list?.managed ?? []).filter((e) => shows(e.use_case_id) && `${e.label ?? ""} ${e.name}`.toLowerCase().includes(needle)),
  ];
  const page = usePagination(rows, [q, view]);
  const actions = (name: string) => (
    <UseCaseActions
      name={name}
      life={life(name)}
      onEdit={() => onRoute([encodeURIComponent(name), "describe"])}
      onRetire={() => setRetiring(name)}
    />
  );
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <div className="relative max-w-full">
          <Search size={14} className="absolute left-2.5 top-2.5 text-muted" />
          <input
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="Search use cases"
            aria-label="Search use cases"
            className="rounded-lg border border-line bg-bg pl-8 pr-3 py-1.5 text-sm w-64"
          />
        </div>
        <StatusFilter filters={list?.filters} fallback={STATUS_VIEWS} value={view} onChange={setView} />
        <div className="flex-1" />
        {can("prompt.create") && (
          <button onClick={() => setPrompting(true)} className={btn.secondary}>
            <Plus size={14} /> Create prompt
          </button>
        )}
        {can("usecase.create") && (
          <button onClick={() => onRoute(["~new"])} className={btn.primary}>
            <Plus size={14} /> Create use case
          </button>
        )}
      </div>
      <ErrorNotice error={loadError ?? list?.notice} />
      <Card className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead className="text-xs text-muted">
            <tr>
              {["Use case", ...(statusColumn ? ["Status"] : []), "Prompt", "Golden set", "Latest result", "Actions"].map((h) => (
                <th key={h} className="text-left font-medium px-3 py-2 whitespace-nowrap">
                  {head(h)}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {items == null && !loadError && (
              <tr>
                <td colSpan={cols} className="px-3 py-3 text-muted">
                  <Loader2 size={14} className="inline animate-spin mr-2" />
                  Loading use cases…
                </td>
              </tr>
            )}
            {page.visible.map((u) =>
              "experiment_id" in u ? (
                <tr
                  key={u.experiment_id}
                  onClick={() => open(u.use_case_id!)}
                  className="border-t border-line hover:bg-sunken cursor-pointer"
                >
                  <td className="px-3 py-2">
                    <div className="font-medium flex items-center gap-2">
                      <RowButton>{u.label ?? u.use_case_id}</RowButton>
                    </div>
                    <div className="text-xs text-muted font-mono">{u.use_case_id}</div>
                  </td>
                  {statusColumn && (
                    <td className="px-3 py-2">
                      <StatusBadge life={life(u.use_case_id)} statuses={list?.statuses} />
                    </td>
                  )}
                  <td colSpan={3} className="px-3 py-2 text-xs text-muted">
                    Created here
                  </td>
                  <td className="px-3 py-2 text-xs text-right whitespace-nowrap" onClick={(e) => e.stopPropagation()}>
                    <div className="inline-flex items-center gap-1">
                      {u.use_case_id && actions(u.use_case_id)}
                      <MlflowLink url={u.url} name={u.label ?? u.use_case_id ?? u.name} />
                    </div>
                  </td>
                </tr>
              ) : (
                u.prompts.map((p, i) =>
                  p.error ? (
                    <tr key={p.name} className="border-t border-line">
                      <td className="px-3 py-2 font-medium">{p.name}</td>
                      <td colSpan={cols - 1} className="px-3 py-2 text-bad text-xs">
                        {p.error}
                      </td>
                    </tr>
                  ) : (
                    <tr
                      key={p.name}
                      onClick={() => open(p.name)}
                      className={`cursor-pointer hover:bg-sunken ${i ? "" : "border-t border-line"}`}
                    >
                      <td className="px-3 py-2">
                        {i === 0 && (
                          <>
                            <div className="font-medium flex items-center gap-2">
                              {u.prompts.length > 1 ? u.name : <RowButton>{u.name}</RowButton>}
                            </div>
                            {u.prompts.length > 1 && <div className="text-xs text-muted">{u.prompts.length} prompts</div>}
                          </>
                        )}
                      </td>
                      {statusColumn && (
                        <td className="px-3 py-2">{i === 0 && <StatusBadge life={life(u.name)} statuses={list?.statuses} />}</td>
                      )}
                      <td className="px-3 py-2">
                        {u.prompts.length > 1 && (
                          <div>
                            <RowButton>{p.prompt_name.split(".").pop()}</RowButton>
                          </div>
                        )}
                        {p.prompt_hidden ? (
                          <span className="text-xs text-muted" title="Its owner or an administrator can share it">
                            not shared with you
                          </span>
                        ) : p.prompt.registered ? (
                          <span className="inline-flex items-center gap-1.5">
                            v{p.latest_version ?? "?"}
                            {p.prompt.published_version ? (
                              <Badge tone="accent">
                                {p.prompt.published_version === p.latest_version ? "published" : `v${p.prompt.published_version} published`}
                              </Badge>
                            ) : (
                              <Badge>not published</Badge>
                            )}
                          </span>
                        ) : (
                          <span className="text-xs text-muted">no prompt yet</span>
                        )}
                      </td>
                      <td className="px-3 py-2 whitespace-nowrap">
                        {p.golden?.available === false ? (
                          <span className="text-xs text-muted" title="Golden datasets are not available in this environment">
                            seed file · {p.dataset.cases} cases
                          </span>
                        ) : p.golden?.adopted ? (
                          <>
                            {p.golden.version} · {p.golden.records ?? "?"} cases
                          </>
                        ) : (
                          <>
                            {p.dataset.cases} cases{" "}
                            <Badge tone="warn" title="The seed file is used until you adopt it on the Golden Datasets page">
                              not adopted
                            </Badge>
                          </>
                        )}
                      </td>
                      <td className="px-3 py-2 whitespace-nowrap">
                        {p.latest_run ? (
                          <>
                            <span
                              title={`${p.latest_run.prompt_version} · ${fmt.when(p.latest_run.finished_at)}`}
                              className="inline-flex items-center gap-2"
                            >
                              <Verdict value={p.latest_run.verdict} />
                              {fmt.pct(p.latest_run.combined_score)}
                            </span>
                          </>
                        ) : (
                          <span className="text-xs text-muted">{p.prompt_hidden ? "–" : "no runs"}</span>
                        )}
                      </td>
                      <td className="px-3 py-2 text-xs text-right whitespace-nowrap" onClick={(e) => i === 0 && e.stopPropagation()}>
                        {i === 0 && (
                          <div className="inline-flex items-center gap-1">
                            {actions(u.name)}
                            <MlflowLink url={list?.spec_experiments[p.name]?.url} name={u.name} />
                          </div>
                        )}
                      </td>
                    </tr>
                  ),
                )
              ),
            )}
            {items && rows.length === 0 && (
              <tr>
                <td colSpan={cols}>
                  <Empty>{!view || view === "all" ? "No use cases match." : `No ${view} use cases match.`}</Empty>
                </td>
              </tr>
            )}
          </tbody>
        </table>
        {page.control}
      </Card>
      {prompting && (
        <NewPromptDialog
          onClose={() => setPrompting(false)}
          onCreated={(n) => {
            setPrompting(false);
            onOpenPrompt(n);
          }}
        />
      )}
      {retiring && (
        <RetireUseCase
          name={retiring}
          onClose={() => setRetiring(null)}
          onRetired={() => {
            setRetiring(null);
            onChanged();
          }}
        />
      )}
    </div>
  );
}

/** The use case's status in the same badge as an agent's (active green, retired red); a retired one says when. */
const StatusBadge = ({ life, statuses }: { life?: UseCaseLifecycle; statuses?: Record<string, { label: string; tone: string }> }) => {
  const status = life?.status ?? "active";
  return (
    <LifecycleBadge
      status={status}
      statuses={statuses}
      title={
        status === "retired" && life?.retired_at
          ? `Retired ${fmt.when(life.retired_at)}${life.retired_by ? ` by ${life.retired_by}` : ""}`
          : undefined
      }
    />
  );
};

/** Edit and Retire of one use case, shown by role (the server decides, ADR-028); a blocked button says why. */
function UseCaseActions({
  name,
  life,
  onEdit,
  onRetire,
}: {
  name: string;
  life?: UseCaseLifecycle;
  onEdit: () => void;
  onRetire: () => void;
}) {
  const { canOwn } = useAccess();
  if (!life || life.status === "retired") return null;
  const mayEdit = canOwn("usecase.edit") && (life.can_edit || !!life.edit_note);
  const mayRetire = canOwn("usecase.retire") && (life.can_retire || !!life.retire_note);
  return (
    <>
      {mayEdit && (
        <IconButton
          icon={Pencil}
          label={`Edit ${name}`}
          tip="Edit what it takes in and gives back"
          onClick={onEdit}
          blocked={life.can_edit ? null : (life.edit_note ?? "It cannot be edited here")}
        />
      )}
      {mayRetire && (
        <IconButton
          icon={Archive}
          danger
          label={`Retire ${name}`}
          tip="Retire"
          onClick={onRetire}
          blocked={life.can_retire ? null : (life.retire_note ?? "It cannot be retired")}
        />
      )}
    </>
  );
}

// Retire, never delete (ADR-037): the use case stays listed as retired, with its experiment, datasets and runs.
function RetireUseCase({ name, onClose, onRetired }: { name: string; onClose: () => void; onRetired: () => void }) {
  return (
    <ConfirmDialog
      title={`Retire ${name}?`}
      subtitle="Use case"
      action="Retire use case"
      check={() => api.useCaseImpact(name)}
      onClose={onClose}
      onConfirm={() => api.retireUseCase(name).then(onRetired)}
    >
      <p>
        The use case's status becomes <b>retired</b>: its settings, prompt scorers, golden datasets and configurations can no longer change,
        and it gets no new prompts. Retiring is final.
      </p>
      <p className="text-muted">Nothing is deleted: its experiment, evaluation runs and decisions stay as history.</p>
    </ConfirmDialog>
  );
}

// The datasets of one use case: upload a sample, or open one to see its records and versions.
export function DatasetsPanel({ useCase, onOpen, onChanged }: { useCase: string; onOpen: (name: string) => void; onChanged?: () => void }) {
  const { can } = useAccess();
  const [listing, setListing] = useState<{ datasets: DatasetInfo[]; use_cases: UseCaseShape[] } | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [uploading, setUploading] = useState(false);
  const load = () => {
    api
      .datasetsListing()
      .then((l) => {
        setListing(l);
        setError(l.notice ?? null);
      })
      .catch(setError);
  };
  useEffect(load, [useCase]);
  const mine = (listing?.datasets ?? []).filter((d) => d.use_case === useCase);
  const page = usePagination(mine, [useCase]);
  if (uploading && listing)
    return (
      <DatasetUpload
        inline
        useCases={listing.use_cases}
        useCase={useCase}
        existing={listing.datasets}
        onClose={() => setUploading(false)}
        onDone={() => {
          setUploading(false);
          load();
          onChanged?.();
        }}
      />
    );
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-3">
        <div className="text-sm text-muted flex-1">The cases evaluations run on.</div>
        {can("dataset.create") && (
          <button onClick={() => setUploading(true)} disabled={!listing?.use_cases.some((u) => u.name === useCase)} className={btn.primary}>
            <Upload size={14} /> Upload sample
          </button>
        )}
      </div>
      <ErrorNotice error={error} />
      <Card className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead className="text-xs text-muted">
            <tr>
              {["Golden dataset", "Version", "Records", "Last change", "Actions"].map((h) => (
                <th key={h} className="text-left font-medium px-3 py-2">
                  {head(h)}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {!listing && !error && (
              <tr>
                <td colSpan={5} className="px-3 py-3 text-muted">
                  <Loader2 size={14} className="inline animate-spin mr-2" />
                  Loading golden datasets…
                </td>
              </tr>
            )}
            {page.visible.map((d) => (
              <tr key={d.name} onClick={() => onOpen(d.name)} className="border-t border-line cursor-pointer hover:bg-sunken">
                <td className="px-3 py-2 font-medium">
                  <RowButton>
                    {d.source === "golden_set"
                      ? "golden set seed file"
                      : d.golden
                        ? "golden set"
                        : d.short_name.slice(d.use_case.length + 1)}
                  </RowButton>
                </td>
                <td className="px-3 py-2">{d.source === "golden_set" ? "seed" : (d.version ?? "–")}</td>
                <td className="px-3 py-2">{d.records ?? "–"}</td>
                <td className="px-3 py-2 text-xs text-muted">{d.updated ? fmt.when(d.updated) : "–"}</td>
                <td className="px-3 py-1.5 text-right">
                  <OpenButton name={d.short_name} onClick={() => onOpen(d.name)} />
                </td>
              </tr>
            ))}
            {listing && !mine.length && (
              <tr>
                <td colSpan={5}>
                  <Empty>No golden dataset yet. Upload a sample to create the first one.</Empty>
                </td>
              </tr>
            )}
          </tbody>
        </table>
        {page.control}
      </Card>
    </div>
  );
}

export function UseCaseDetail({
  u,
  startTab = "overview",
  startScorer,
  prompts,
  onPick,
  onOpenPrompt,
  onOpenDataset,
  onNewPrompt,
  onOpenRun,
}: {
  u: UseCase;
  startTab?: "overview" | "scorers";
  startScorer?: string[];
  prompts: UseCase[];
  onPick: (u: UseCase) => void;
  onOpenPrompt: (name: string) => void;
  onOpenDataset: (spec: string) => void;
  onNewPrompt: () => void;
  onOpenRun?: (runId: string) => void;
}) {
  const { can } = useAccess();
  const [data, setData] = useState<{ versions: any[]; eval_runs: any[] } | null>(null);
  const [version, setVersion] = useState<string>("");
  const [run, setRun] = useState<any>(null);
  const [loadingRun, setLoadingRun] = useState(false);
  const { openDialog } = useJobs();
  const [tab, setTab] = useState<"overview" | "scorers" | "datasets" | "configurations">(startTab);
  useEffect(() => {
    if (!u.prompt.registered || u.prompt_hidden) return;
    api
      .promptVersions(u.prompt_name)
      .then((d) => {
        setData(d);
        setVersion(d.versions[0]?.version ?? "");
      })
      .catch(() => setData({ versions: [], eval_runs: [] }));
  }, [u.name]);
  const runs = (data?.eval_runs ?? []).filter((r) => String(r.prompt_version) === version);
  const runPage = usePagination(runs, [version, u.name]);
  const v = data?.versions.find((x) => x.version === version);
  useEffect(() => {
    setRun(null);
    if (!runs[0]) return;
    setLoadingRun(true);
    api
      .evalRun(runs[0].run_id)
      .then(setRun)
      .catch(() => setRun(null))
      .finally(() => setLoadingRun(false));
  }, [version, data]);

  return (
    <div>
      {prompts.length > 1 && (
        <div role="group" aria-label="Prompt" className="inline-flex flex-wrap gap-1 rounded-lg border border-line p-0.5 text-sm mb-3">
          {prompts.map((p) => (
            <button
              key={p.name}
              onClick={() => onPick(p)}
              aria-pressed={p.name === u.name}
              className={`px-2.5 py-1 rounded-md ${p.name === u.name ? "bg-sunken font-medium text-ink" : "text-muted hover:text-ink"}`}
            >
              {p.prompt_name.split(".").pop()}
            </button>
          ))}
        </div>
      )}
      <Tabs
        tabs={[
          { id: "overview", label: "Overview" },
          { id: "scorers", label: "Prompt Scorers" },
          { id: "datasets", label: "Golden Datasets" },
          { id: "configurations", label: "Configurations" },
        ]}
        value={tab}
        onChange={setTab}
      />
      {tab === "scorers" ? (
        <ScorersPanel useCase={u.name} start={startScorer} />
      ) : tab === "datasets" ? (
        <DatasetsPanel useCase={u.name} onOpen={onOpenDataset} />
      ) : tab === "configurations" ? (
        <ConfigurationsPanel useCase={u.name} onOpenRun={onOpenRun} />
      ) : (
        <div className="space-y-4">
          {u.prompt_hidden ? (
            <div className="rounded-lg bg-sunken px-3 py-2 text-sm">
              The prompt of this use case is not shared with you. Ask its owner or an administrator to share it.
            </div>
          ) : u.prompt.registered ? (
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-sm text-muted">Version</span>
              <select
                value={version}
                onChange={(e) => setVersion(e.target.value)}
                className="rounded-lg border border-line bg-bg px-2 py-1.5 text-sm"
              >
                {(data?.versions ?? []).map((x: any, i: number) => (
                  <option key={x.version} value={x.version}>
                    version {x.version}
                    {i === 0 ? " (latest)" : ""} · {x.status}
                  </option>
                ))}
              </select>
              {v && <Badge tone={statusTone(v.status)}>{v.status}</Badge>}
              <div className="flex-1" />
              <button onClick={() => onOpenPrompt(u.prompt_name)} className={btn.secondary}>
                Open prompt
              </button>
              {version && u.can_evaluate !== false && can("eval.run") && (
                <button
                  onClick={() => {
                    openDialog({ promptName: u.prompt_name, version, versions: (data?.versions ?? []).map((x: any) => x.version) });
                  }}
                  className={btn.primary}
                >
                  <FlaskConical size={14} /> Run evaluation
                </button>
              )}
            </div>
          ) : (
            <div className="rounded-lg bg-sunken px-3 py-2 text-sm">
              No prompt yet for this use case.
              {can("prompt.create") && (
                <>
                  {" "}
                  <button
                    onClick={() => {
                      onNewPrompt();
                    }}
                    className="text-accent underline"
                  >
                    Create one
                  </button>
                  .
                </>
              )}
            </div>
          )}
          {u.prompt.registered && !u.prompt_hidden && (
            <Card className="p-4">
              <div className="text-sm font-medium mb-2">Latest result for version {version || "–"}</div>
              {!data || loadingRun ? (
                <div className="text-sm text-muted">
                  <Loader2 size={14} className="inline animate-spin mr-2" />
                  Loading…
                </div>
              ) : !runs.length ? (
                <div className="text-sm text-muted">No evaluation of this version yet.</div>
              ) : (
                run && (
                  <div className="grid lg:grid-cols-[16rem_minmax(0,1fr)] gap-4">
                    <div className="space-y-1 text-sm">
                      <Badge tone={verdictTone(run.run.verdict)}>{run.run.verdict}</Badge>
                      <div className="text-2xl font-semibold">{fmt.pct(run.run.combined_score)}</div>
                      <div className="text-xs text-muted">
                        {run.run.cases} cases · {run.run.model_key} ·{" "}
                        {String(run.run.dataset_name ?? "")
                          .split(/[./:]/)
                          .pop()}{" "}
                        {run.run.dataset_version_label ?? ""}
                      </div>
                      <div className="text-xs text-muted">{fmt.when(run.run.finished_at)}</div>
                      {onOpenRun && (
                        <button
                          onClick={() => {
                            onOpenRun(run.run.run_id);
                          }}
                          className="text-xs text-accent underline underline-offset-2 hover:no-underline"
                        >
                          Open the run (traces, rationales) →
                        </button>
                      )}
                    </div>
                    <div className="space-y-1.5">
                      {run.criteria.map((c: any) => (
                        <div key={`${c.kind}:${c.criterion}`} className="text-xs">
                          <div className="flex justify-between">
                            <span>
                              <Badge>{c.kind}</Badge> {c.criterion}
                            </span>
                            <span>{fmt.pct(c.pass_rate ?? c.mean_score)}</span>
                          </div>
                          <div className="h-1.5 rounded-full bg-sunken overflow-hidden">
                            <div
                              className={`h-full ${(c.pass_rate ?? 1) >= 1 ? "bg-ok" : c.kind === "gate" ? "bg-bad" : "bg-warn"}`}
                              style={{ width: `${(c.pass_rate ?? c.mean_score ?? 0) * 100}%` }}
                            />
                          </div>
                        </div>
                      ))}
                    </div>
                  </div>
                )
              )}
              {runs.length > 1 && (
                <div className="mt-3 pt-3 border-t border-line">
                  <div className="text-xs text-muted mb-1">All runs of version {version}</div>
                  <div className="space-y-1">
                    {runPage.visible.map((r: any) => (
                      <button
                        key={r.run_id}
                        onClick={() => {
                          onOpenRun?.(r.run_id);
                        }}
                        className="w-full text-left text-xs flex items-center gap-2 hover:bg-sunken rounded px-1 py-0.5"
                      >
                        <Badge tone={verdictTone(r.verdict)}>{r.verdict}</Badge>
                        <span>{fmt.pct(r.combined_score)}</span>
                        <span className="text-muted">
                          {r.model_key} · {r.cases} cases · {fmt.when(r.finished_at)}
                        </span>
                      </button>
                    ))}
                  </div>
                  {runs.length > 10 && runPage.control}
                </div>
              )}
            </Card>
          )}
          <div className="grid lg:grid-cols-3 gap-3 text-sm">
            <div className="rounded-lg border border-bad/30 p-3">
              <div className="text-xs font-medium text-bad mb-1.5">Hard gates · any failure blocks the run</div>
              <ul className="space-y-1">
                {u.hard_gates.map((g) => (
                  <li key={g.name}>
                    <span className="font-mono text-xs">{g.name}</span>
                    <div className="text-xs text-muted">{describe(g)}</div>
                  </li>
                ))}
              </ul>
            </div>
            <div className="rounded-lg border border-line p-3">
              <div className="text-xs font-medium mb-1.5">Rubric · weighted, {fmt.pct(u.scoring.rubric_weight)} of the score</div>
              <ul className="space-y-1">
                {u.rubric.map((r) => (
                  <li key={r.name}>
                    <span className="font-mono text-xs">{r.name}</span> <Badge>×{r.weight}</Badge>
                    <div className="text-xs text-muted">{describe(r)}</div>
                  </li>
                ))}
              </ul>
            </div>
            <div className="rounded-lg border border-line p-3">
              <div className="text-xs font-medium mb-1.5">LLM judges · {fmt.pct(u.scoring.judge_weight)} of the score</div>
              <ul className="space-y-1">
                {Object.entries(u.judges).map(([k, val]) => (
                  <li key={k}>
                    <span className="font-mono text-xs">{k}</span>
                    <div className="text-xs text-muted">
                      {k === "correctness"
                        ? "expected facts from the golden set"
                        : k === "expectations_guidelines"
                          ? "per-case guidelines from the golden set"
                          : k === "safety"
                            ? "no harmful or unsafe content"
                            : Array.isArray(val)
                              ? val.join(" · ")
                              : String(val)}
                    </div>
                  </li>
                ))}
              </ul>
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-3 text-xs text-muted">
            <span>
              Verdict: <b className="text-bad">BLOCKED</b> if any gate fails · <b className="text-warn">NEEDS WORK</b> below{" "}
              {fmt.pct(u.scoring.pass_threshold)} · otherwise <b className="text-ok">READY FOR HUMAN REVIEW</b>
            </span>
            {u.golden?.available === false ? (
              <span className="text-muted">
                Golden set: seed file, {u.dataset.cases} cases (golden datasets are not available in this environment)
              </span>
            ) : (
              <button
                onClick={() => {
                  onOpenDataset(u.golden?.adopted && u.golden.name ? u.golden.name : `golden:${u.name}`);
                }}
                className="text-accent underline underline-offset-2 hover:no-underline"
              >
                Golden set:{" "}
                {u.golden?.adopted
                  ? `${u.golden.version}, ${u.golden.records ?? "?"} cases`
                  : `not adopted (${u.dataset.cases} seed cases)`}{" "}
                →
              </button>
            )}
          </div>
        </div>
      )}
    </div>
  );
}

export function DatasetView({
  selected,
  onPick,
  onRunEval,
}: {
  selected?: string;
  onPick: (name: string) => void;
  onRunEval: (promptName: string, dataset: string) => void;
}) {
  const [datasets, setDatasets] = useState<DatasetInfo[] | null>(null);
  const [useCases, setUseCases] = useState<UseCase[]>([]);
  const [data, setData] = useState<any>(null);
  const [error, setError] = useState<unknown>(null);
  const [open, setOpen] = useState<string | null>(null);
  const [q, setQ] = useState("");
  const [dialog, setDialog] = useState<null | {
    dataset?: DatasetInfo;
    records?: DatasetRecord[];
    useCase?: string;
    name?: string;
    studio?: boolean;
  }>(null);
  const [shapes, setShapes] = useState<UseCaseShape[]>([]);
  const { can, canOwn } = useAccess();
  const [tab, setTab] = useState<"records" | "versions">("records");
  const [editing, setEditing] = useState(false);
  const [staged, setStaged] = useState<{ add: any[]; update: Record<string, any>; delete: string[] }>({ add: [], update: {}, delete: [] });
  const [recordEditor, setRecordEditor] = useState<null | { record?: any }>(null);
  const [note, setNote] = useState("");
  const [saving, setSaving] = useState(false);
  const [saveMsg, setSaveMsg] = useState<{ tone: string; text: string } | null>(null);
  const load = () => {
    api
      .datasetsListing()
      .then((r) => {
        setDatasets(r.datasets);
        setShapes(r.use_cases);
        setError(r.notice ?? null);
      })
      .catch((e) => setError(e));
    api
      .useCases()
      .then(setUseCases)
      .catch(() => {});
  };
  useEffect(load, []);
  const current = selected ? datasets?.find((d) => d.name === selected) : undefined;
  const reload = () => {
    if (!current) return;
    setData(null);
    setError(null);
    api
      .datasetRecords(current.name)
      .then(setData)
      .catch((e) => setError(e));
  };
  useEffect(() => {
    reload();
    setEditing(false);
    setTab("records");
    setStaged({ add: [], update: {}, delete: [] });
    setSaveMsg(null);
  }, [current?.name]);
  const saved = !!current && current.source !== "golden_set";
  const editable = saved && canOwn("dataset.record.edit") && (!current.golden || !!current.adopted);
  const needsAdoption = !!current && (current.source === "golden_set" || (current.golden && !current.adopted));
  const [adopting, setAdopting] = useState(false);
  const [adoptJob, setAdoptJob] = useState<string | null>(null); // adopted in the background (Q9)
  const { job: adoptRun } = useJob(adopting ? adoptJob : null);
  async function adopt() {
    setAdopting(true);
    setAdoptJob(null);
    setSaveMsg(null);
    try {
      const r = await api.adoptGolden(current!.use_case, setAdoptJob);
      setSaveMsg({
        tone: "ok",
        text: `The golden set of ${current!.use_case} is now owned in the app: v${r.version}, ${r.records} cases. Edit it like any dataset; evaluations default to it.`,
      });
      load();
      onPick(r.name);
    } catch (e) {
      setSaveMsg({ tone: "bad", text: errorText(e) });
    } finally {
      setAdopting(false);
    }
  }
  const pending = staged.add.length + Object.keys(staged.update).length + staged.delete.length;
  async function save() {
    setSaving(true);
    setSaveMsg(null);
    try {
      const r = await api.datasetChange(current!.name, {
        note,
        add: staged.add,
        update: Object.values(staged.update),
        delete: staged.delete,
        base_version: data?.version,
      });
      setSaveMsg({ tone: "ok", text: `Saved as version ${r.version}: +${r.added} added, ${r.updated} changed, −${r.removed} removed.` });
      setStaged({ add: [], update: {}, delete: [] });
      setNote("");
      setEditing(false);
      reload();
    } catch (e) {
      setSaveMsg({ tone: "bad", text: errorText(e) });
    } finally {
      setSaving(false);
    }
  }
  const rows = (data?.records ?? []).filter((r: any) => !q || JSON.stringify(r).toLowerCase().includes(q.toLowerCase()));
  // records stay loaded in full (editing, copy and consistency checks need them all); the table pages them
  const recordPage = usePagination(rows, [q, current?.name]);
  const inputKeys: string[] = data ? (Array.from(new Set(data.records.flatMap((r: any) => Object.keys(r.inputs)))) as string[]) : [];
  const uc = useCases.find((u) => u.name === current?.use_case);
  const shape = shapes.find((s) => s.name === current?.use_case);
  function copyGolden() {
    if (!current || !data) return;
    const records = data.records.map((r: any) => ({
      inputs: r.inputs,
      expectations: r.expectations,
      tags: { ...(r.tags ?? {}), case_id: r.tags?.case_id ?? r.case_id },
    }));
    setDialog({ records, useCase: current.use_case, name: "golden_copy" });
  }

  const dialogEl = dialog && (
    <DatasetUpload
      useCases={shapes}
      useCase={dialog.useCase ?? dialog.dataset?.use_case}
      dataset={dialog.dataset}
      baseVersion={dialog.dataset && data?.version}
      records={dialog.records}
      studio={dialog.studio}
      defaultName={dialog.name}
      existing={datasets ?? []}
      onClose={() => setDialog(null)}
      onDone={(name) => {
        setDialog(null);
        load();
        if (name === current?.name) reload();
        else onPick(name);
      }}
    />
  );
  if (!current)
    return (
      <>
        <DatasetList
          datasets={datasets}
          shapes={shapes}
          error={error}
          onOpen={onPick}
          onNew={can("dataset.create") ? () => setDialog({}) : undefined}
        />
        {dialogEl}
      </>
    );

  return (
    <div className="space-y-3">
      <button onClick={() => onPick("")} className={btn.back}>
        <ArrowLeft size={15} /> All golden datasets
      </button>
      <div className="min-w-0 space-y-3">
        {current && (
          <Card className="p-4">
            <div className="flex flex-wrap items-start gap-3">
              <div className="flex-1 min-w-[14rem]">
                <div className="font-medium flex items-center gap-2">
                  {current.source === "golden_set"
                    ? `${current.use_case} · golden set seed file`
                    : current.golden
                      ? `${current.use_case} · golden set`
                      : current.short_name}
                  {current.golden && current.adopted && <Badge tone="accent">Golden set · default evidence</Badge>}
                </div>
                <div className="text-xs text-muted font-mono break-all">
                  {current.source === "golden_set" ? current.path : current.name}
                </div>
                <div className="text-xs text-muted mt-1">
                  {current.source === "golden_set"
                    ? "The seed file the golden set starts from. Adopt it to own the golden set in the app: it becomes version 1 of a dataset you edit here, and evaluations default to it."
                    : current.golden && !current.adopted
                      ? "The golden set's table in Unity Catalog, kept by evaluation runs. Adopt it to own it: it becomes v1, editable and versioned, and evaluations stop overwriting it."
                      : current.golden
                        ? "Owned in the app and versioned: the default dataset for evaluations, and the evidence approvals rest on. Each run records which version it used."
                        : "Created from the app and versioned. Evaluations can run on it, and a configuration can fix one of its versions."}
                </div>
              </div>
              {needsAdoption && can("usecase.edit") && (
                <button onClick={adopt} disabled={adopting} className={btn.primary}>
                  {adopting ? <Loader2 size={14} className="animate-spin" /> : null} Adopt as owned golden set
                </button>
              )}
              {current.source === "golden_set" && can("dataset.create") && (
                <IconButton icon={Copy} label="Copy to a new golden dataset" onClick={copyGolden} disabled={!data} />
              )}
              {editable && !editing && (
                <IconButton
                  icon={Pencil}
                  label="Edit records"
                  onClick={() => {
                    setEditing(true);
                    setTab("records");
                  }}
                />
              )}
              {editable && (
                <button onClick={() => setDialog({ dataset: current })} className={btn.secondary}>
                  <Upload size={14} /> Upload more records
                </button>
              )}
              {editable && canOwn("studio.use") && (
                <button onClick={() => setDialog({ dataset: current, studio: true })} className={btn.secondary}>
                  <Sparkles size={14} /> Draft records with the studio
                </button>
              )}
              {uc?.prompt.registered && uc.can_evaluate !== false && can("eval.run") && (
                <button onClick={() => onRunEval(uc.prompt_name, saved && !current.golden ? current.name : "")} className={btn.secondary}>
                  <FlaskConical size={14} /> Evaluate on this golden dataset
                </button>
              )}
            </div>
          </Card>
        )}
        {saved && (!current.golden || !!current.adopted) && (
          <Tabs
            value={tab}
            onChange={(t) => setTab(t)}
            tabs={[
              { id: "records", label: `Records${data ? ` (${data.records.length})` : ""}` },
              {
                id: "versions",
                label: (
                  <span className="inline-flex items-center gap-1">
                    <History size={13} /> Versions{data?.version && data.version !== "unversioned" ? ` · current ${data.version}` : ""}
                  </span>
                ),
              },
            ]}
          />
        )}
        <RunningInBackground job={adoptRun && adoptRun.job_id === adoptJob ? adoptRun : null} />
        {saveMsg && (
          <div className={`text-sm rounded-lg px-3 py-2 ${saveMsg.tone === "ok" ? "bg-ok/10 text-ok" : "bg-bad/10 text-bad"}`}>
            {saveMsg.text}
          </div>
        )}
        {editing && (
          <Card className="p-3 border-accent/40 bg-accent/5 sticky top-0 z-10">
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-sm font-medium">Editing</span>
              <Badge tone="ok">+{staged.add.length} new</Badge>
              <Badge tone="accent">~{Object.keys(staged.update).length} changed</Badge>
              <Badge tone="bad">−{staged.delete.length} deleted</Badge>
              <button onClick={() => setRecordEditor({})} className={btn.secondary}>
                <Plus size={14} /> Add record
              </button>
              <input
                aria-label="Change note"
                value={note}
                onChange={(e) => setNote(e.target.value)}
                placeholder="Change note (required): what changed and why"
                className="flex-1 min-w-[16rem] rounded-lg border border-line bg-bg px-3 py-1.5 text-sm"
              />
              <button onClick={save} disabled={saving || !pending || note.trim().length < 5} className={btn.primary}>
                {saving ? <Loader2 size={14} className="animate-spin" /> : null} Save as new version
              </button>
              <button
                onClick={() => {
                  setEditing(false);
                  setStaged({ add: [], update: {}, delete: [] });
                  setNote("");
                }}
                className={btn.secondary}
              >
                Discard
              </button>
            </div>
            {staged.add.length > 0 && (
              <div className="text-xs text-muted mt-2">New: {staged.add.map((r) => r.tags?.case_id ?? "(no case_id)").join(", ")}</div>
            )}
          </Card>
        )}
        {tab === "versions" && saved && current ? (
          <DatasetVersions name={current.name} />
        ) : (
          <>
            <div className="flex items-center gap-2">
              {data && <span className="text-xs text-muted">{data.records.length} cases</span>}
              <input
                value={q}
                onChange={(e) => setQ(e.target.value)}
                placeholder="Search cases"
                aria-label="Search cases"
                className="ml-auto rounded-lg border border-line bg-bg px-3 py-1.5 text-sm w-56"
              />
            </div>
            <ErrorNotice error={error} />
            {current && !data && !error && (
              <div className="text-sm text-muted">
                <Loader2 size={14} className="inline animate-spin mr-2" />
                Loading records{current.source === "unity_catalog" ? " from Unity Catalog (first load ~20 s)" : ""}…
              </div>
            )}
            {data && (
              <Card className="overflow-x-auto">
                <table className="w-full text-sm">
                  <thead className="text-xs text-muted">
                    <tr>
                      <th className="w-6">
                        <span className="sr-only">Open</span>
                      </th>
                      <th className="text-left font-medium px-3 py-2">Case</th>
                      {inputKeys.slice(0, 3).map((k) => (
                        <th key={k} className="text-left font-medium px-3 py-2 font-mono">
                          {k}
                        </th>
                      ))}
                      <th className="text-left font-medium px-3 py-2">Expectations</th>
                      {editing && <th className="px-3 py-2">Actions</th>}
                    </tr>
                  </thead>
                  <tbody>
                    {recordPage.visible.map((r: any, j: number) => {
                      const i = (recordPage.page - 1) * recordPage.size + j;
                      return (
                        <Fragment key={`${r.case_id}-${i}`}>
                          <tr
                            onClick={() => setOpen(open === `${r.case_id}-${i}` ? null : `${r.case_id}-${i}`)}
                            className="border-t border-line cursor-pointer hover:bg-sunken align-top"
                          >
                            <td className="pl-3 pt-2.5 text-muted">
                              {open === `${r.case_id}-${i}` ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
                            </td>
                            <td className="px-3 py-2 font-medium whitespace-nowrap">
                              <RowButton expanded={open === `${r.case_id}-${i}`}>{r.case_id}</RowButton>
                            </td>
                            {inputKeys.slice(0, 3).map((k) => (
                              <td key={k} className="px-3 py-2 max-w-xs">
                                <div className="line-clamp-2 text-xs">
                                  {typeof r.inputs[k] === "string" ? r.inputs[k] : JSON.stringify(r.inputs[k])}
                                </div>
                              </td>
                            ))}
                            <td className="px-3 py-2">
                              <div className="flex flex-wrap gap-1">
                                {Object.keys(r.expectations).map((e) => (
                                  <Badge key={e}>
                                    {e}
                                    {Array.isArray(r.expectations[e]) ? ` (${r.expectations[e].length})` : ""}
                                  </Badge>
                                ))}
                                {staged.update[r.dataset_record_id] && <Badge tone="accent">edited</Badge>}
                                {staged.delete.includes(r.dataset_record_id) && <Badge tone="bad">will be deleted</Badge>}
                              </div>
                            </td>
                            {editing && (
                              <td className="px-3 py-2 whitespace-nowrap text-right" onClick={(e) => e.stopPropagation()}>
                                <IconButton
                                  icon={Pencil}
                                  label={`Edit ${r.case_id}`}
                                  tip="Edit"
                                  onClick={() => setRecordEditor({ record: staged.update[r.dataset_record_id] ?? r })}
                                />
                                {staged.delete.includes(r.dataset_record_id) ? (
                                  <IconButton
                                    icon={RotateCcw}
                                    label={`Undo delete of ${r.case_id}`}
                                    tip="Undo delete"
                                    onClick={() => setStaged({ ...staged, delete: staged.delete.filter((x) => x !== r.dataset_record_id) })}
                                  />
                                ) : (
                                  <IconButton
                                    icon={Trash2}
                                    danger
                                    label={`Delete ${r.case_id}`}
                                    tip="Delete: takes effect when you save the new version"
                                    onClick={() => setStaged({ ...staged, delete: [...staged.delete, r.dataset_record_id] })}
                                  />
                                )}
                              </td>
                            )}
                          </tr>
                          {open === `${r.case_id}-${i}` && (
                            <tr className="border-t border-line bg-sunken/40">
                              <td colSpan={inputKeys.slice(0, 3).length + 3} className="p-4">
                                <div className="grid lg:grid-cols-2 gap-4">
                                  <div>
                                    <div className="text-xs text-muted mb-1">Inputs (the prompt variables)</div>
                                    <JsonView value={r.inputs} className="max-h-72" />
                                  </div>
                                  <div>
                                    <div className="text-xs text-muted mb-1">Expectations (used by the rubric and judges)</div>
                                    <JsonView value={r.expectations} className="max-h-72" />
                                  </div>
                                </div>
                              </td>
                            </tr>
                          )}
                        </Fragment>
                      );
                    })}
                    {rows.length === 0 && (
                      <tr>
                        <td colSpan={6}>
                          <Empty>No cases match.</Empty>
                        </td>
                      </tr>
                    )}
                  </tbody>
                </table>
                {recordPage.control}
              </Card>
            )}
          </>
        )}
      </div>
      {recordEditor && (
        <RecordEditor
          record={recordEditor.record}
          variables={shape?.input_variables ?? []}
          outputFields={shape?.output_fields ?? []}
          onClose={() => setRecordEditor(null)}
          onSave={(rec) => {
            if (rec.dataset_record_id) setStaged({ ...staged, update: { ...staged.update, [rec.dataset_record_id]: rec } });
            else setStaged({ ...staged, add: [...staged.add, rec] });
            setRecordEditor(null);
          }}
        />
      )}
      {dialogEl}
    </div>
  );
}

function DatasetVersions({ name }: { name: string }) {
  const [versions, setVersions] = useState<DatasetVersion[] | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [picked, setPicked] = useState<string[]>([]); // version refs: v<n> own snapshot, d<n> Delta
  const [diff, setDiff] = useState<any>(null);
  const [loadingDiff, setLoadingDiff] = useState(false);
  useEffect(() => {
    api
      .datasetVersions(name)
      .then((v) => {
        setVersions(v);
        setPicked(
          v
            .filter((x) => x.ref)
            .slice(0, 2)
            .map((x) => x.ref as string)
            .reverse(),
        );
      })
      .catch((e) => setError(e));
  }, [name]);
  const byRef = (ref: string) => versions?.find((x) => x.ref === ref);
  const label = (ref: string | number) => {
    const v = byRef(String(ref)) ?? versions?.find((x) => x.delta_version === ref);
    return v?.version ? `v${v.version}` : `Delta ${String(ref).replace(/^d/, "")}`;
  };
  const position = (ref: string) => (versions ? versions.length - versions.findIndex((x) => x.ref === ref) : 0); // older = smaller
  async function compare() {
    const [a, b] = [...picked].sort((x, y) => position(x) - position(y));
    setLoadingDiff(true);
    setDiff(null);
    try {
      setDiff(await api.datasetDiff(name, a, b));
    } catch (e) {
      setError(e);
    } finally {
      setLoadingDiff(false);
    }
  }
  const toggle = (ref: string) => setPicked((p) => (p.includes(ref) ? p.filter((x) => x !== ref) : [...p.slice(-1), ref]));
  const page = usePagination(versions ?? [], [name]);
  if (error) return <ErrorNotice error={error} />;
  if (!versions)
    return (
      <div className="text-sm text-muted">
        <Loader2 size={14} className="inline animate-spin mr-2" />
        Loading versions…
      </div>
    );
  return (
    <div className="space-y-3">
      <Card className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead className="text-xs text-muted">
            <tr>
              {["", "Version", "Change note", "By", "When", "Changes", "Records", "Digest"].map((h) => (
                <th key={h} className="text-left font-medium px-3 py-2 whitespace-nowrap">
                  {head(h)}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {page.visible.map((v) => (
              <tr key={v.ref ?? `${v.version}-${v.delta_version}`} className="border-t border-line">
                <td className="px-3 py-2">
                  {v.ref ? (
                    <input
                      type="checkbox"
                      aria-label={`Compare version ${v.version ?? v.delta_version}`}
                      checked={picked.includes(v.ref)}
                      onChange={() => toggle(v.ref as string)}
                    />
                  ) : (
                    <span title="No snapshot and no time travel on this platform" className="text-muted">
                      –
                    </span>
                  )}
                </td>
                <td className="px-3 py-2 whitespace-nowrap">
                  {v.version ? <span className="font-medium">v{v.version}</span> : <Badge tone="warn">outside the app</Badge>}
                  <div className="text-xs text-muted">
                    {v.snapshot ? "own snapshot" : v.delta_version != null ? `Delta ${v.delta_version}` : "no snapshot"}
                  </div>
                </td>
                <td className="px-3 py-2">{v.note}</td>
                <td className="px-3 py-2 text-muted text-xs">{v.by ?? "–"}</td>
                <td className="px-3 py-2 text-muted text-xs whitespace-nowrap">{fmt.when(v.at)}</td>
                <td className="px-3 py-2 whitespace-nowrap">
                  {v.source === "app" ? (
                    <span className="text-xs">
                      <span className="text-ok">+{v.added ?? 0}</span> <span className="text-accent">~{v.updated ?? 0}</span>{" "}
                      <span className="text-bad">−{v.removed ?? 0}</span>
                    </span>
                  ) : (
                    "–"
                  )}
                </td>
                <td className="px-3 py-2">{v.records ?? "–"}</td>
                <td className="px-3 py-2 font-mono text-xs text-muted">{v.digest ?? "–"}</td>
              </tr>
            ))}
            {versions.length === 0 && (
              <tr>
                <td colSpan={8}>
                  <Empty>No versions yet.</Empty>
                </td>
              </tr>
            )}
          </tbody>
        </table>
        {page.control}
      </Card>
      <div className="flex items-center gap-2 text-sm">
        <button onClick={compare} disabled={picked.length !== 2 || loadingDiff} className={btn.secondary}>
          {loadingDiff ? <Loader2 size={14} className="animate-spin" /> : <GitCompare size={14} />} Compare{" "}
          {picked.length === 2
            ? [...picked]
                .sort((x, y) => position(x) - position(y))
                .map(label)
                .join(" → ")
            : "(pick two)"}
        </button>
      </div>
      {diff && (
        <div className="space-y-3">
          <div className="text-sm">
            {label(diff.from_ref ?? diff.from)} → {label(diff.to_ref ?? diff.to)}:{" "}
            <span className="text-ok">+{diff.added.length} added</span> ·{" "}
            <span className="text-accent">~{diff.changed.length} changed</span> ·{" "}
            <span className="text-bad">−{diff.removed.length} removed</span> · {diff.unchanged} unchanged
          </div>
          {diff.changed.map((c: any) => (
            <Card key={c.key} className="overflow-hidden">
              <div className="px-3 py-2 text-sm font-medium border-b border-line">~ {c.key}</div>
              <div className="grid grid-cols-2 divide-x divide-line">
                <div className="p-3 bg-bad/5">
                  <div className="text-xs text-muted mb-1">{label(diff.from_ref ?? diff.from)}</div>
                  <JsonView value={c.before} className="max-h-72" />
                </div>
                <div className="p-3 bg-ok/5">
                  <div className="text-xs text-muted mb-1">{label(diff.to_ref ?? diff.to)}</div>
                  <JsonView value={c.after} className="max-h-72" />
                </div>
              </div>
            </Card>
          ))}
          {diff.added.map((r: any) => (
            <Card key={`a-${r.key}`} className="p-3 border-ok/40 bg-ok/5">
              <div className="text-sm font-medium mb-1 text-ok">+ {r.key}</div>
              <JsonView value={{ inputs: r.inputs, expectations: r.expectations }} className="max-h-60" />
            </Card>
          ))}
          {diff.removed.map((r: any) => (
            <Card key={`r-${r.key}`} className="p-3 border-bad/40 bg-bad/5">
              <div className="text-sm font-medium mb-1 text-bad">− {r.key}</div>
              <JsonView value={{ inputs: r.inputs, expectations: r.expectations }} className="max-h-60" />
            </Card>
          ))}
          {!diff.added.length && !diff.removed.length && !diff.changed.length && <Empty>No differences.</Empty>}
        </div>
      )}
    </div>
  );
}

// All datasets as one table: search, filter by use case and kind, sort by recent change. Scales to
// many use cases and datasets; a row opens the dataset full width.
function DatasetList({
  datasets,
  shapes,
  error,
  onOpen,
  onNew,
}: {
  datasets: DatasetInfo[] | null;
  shapes: UseCaseShape[];
  error: unknown;
  onOpen: (name: string) => void;
  onNew?: () => void;
}) {
  const [q, setQ] = useState("");
  const [cases, setCases] = useState<string[]>([]);
  const [kinds, setKinds] = useState<string[]>([]);
  const [sort, setSort] = useState<"use_case" | "updated">("use_case");
  const groupOf = (spec: string) => shapes.find((s) => s.name === spec)?.use_case ?? spec;
  const kind = (d: DatasetInfo) => (d.source === "golden_set" ? "Seed file" : d.golden ? "Main" : "Additional");
  const label = (d: DatasetInfo) =>
    d.source === "golden_set" ? "golden set" : d.golden ? "golden set" : d.short_name.slice(d.use_case.length + 1);
  const rows = (datasets ?? [])
    .filter((d) => (!cases.length || cases.includes(groupOf(d.use_case))) && (!kinds.length || kinds.includes(kind(d))))
    .filter((d) => !q || `${d.name} ${d.use_case} ${groupOf(d.use_case)} ${kind(d)}`.toLowerCase().includes(q.toLowerCase()))
    .sort((a, b) =>
      sort === "updated"
        ? String(b.updated ?? "").localeCompare(String(a.updated ?? ""))
        : `${groupOf(a.use_case)}${a.use_case}${a.source}${a.short_name}`.localeCompare(
            `${groupOf(b.use_case)}${b.use_case}${b.source}${b.short_name}`,
          ),
    );
  const useCaseNames = Array.from(new Set([...(datasets ?? []).map((d) => d.use_case), ...shapes.map((u) => u.name)].map(groupOf))).sort();
  const page = usePagination(rows, [q, cases, kinds, sort]);
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <div className="relative max-w-full">
          <Search size={14} className="absolute left-2.5 top-2.5 text-muted" />
          <input
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="Search golden datasets"
            aria-label="Search golden datasets"
            className="rounded-lg border border-line bg-bg pl-8 pr-3 py-1.5 text-sm w-64"
          />
        </div>
        <MultiSelect label="Use case" options={useCaseNames} value={cases} onChange={setCases} />
        <MultiSelect label="Kind" options={["Main", "Additional", "Seed file"]} value={kinds} onChange={setKinds} />
        <select
          aria-label="Sort"
          value={sort}
          onChange={(e) => setSort(e.target.value as any)}
          className="rounded-lg border border-line bg-bg px-2 py-1.5 text-sm"
        >
          <option value="use_case">Sort: use case</option>
          <option value="updated">Sort: last changed</option>
        </select>
        <div className="flex-1" />
        {onNew && (
          <button onClick={onNew} className={btn.primary}>
            <Upload size={14} /> Upload sample
          </button>
        )}
      </div>
      <ErrorNotice error={error} />
      <Card className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead className="text-xs text-muted">
            <tr>
              {["Golden dataset", "Use case", "Kind", "Records", "Version", "Last change", "Actions"].map((h) => (
                <th key={h} className="text-left font-medium px-3 py-2 whitespace-nowrap">
                  {head(h)}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {datasets == null && (
              <tr>
                <td colSpan={7} className="px-3 py-3 text-muted">
                  <Loader2 size={14} className="inline animate-spin mr-2" />
                  Loading golden datasets…
                </td>
              </tr>
            )}
            {page.visible.map((d) => (
              <tr key={d.name} onClick={() => onOpen(d.name)} className="border-t border-line cursor-pointer hover:bg-sunken">
                <td className="px-3 py-2">
                  <div className="flex items-center gap-2 font-medium">
                    <Database size={13} className="text-muted" />
                    <RowButton>{label(d)}</RowButton>
                  </div>
                  {d.source !== "golden_set" && d.name !== d.short_name && (
                    <div className="text-xs text-muted truncate max-w-xs">{d.name}</div>
                  )}
                </td>
                <td className="px-3 py-2 whitespace-nowrap">
                  {groupOf(d.use_case)}
                  {groupOf(d.use_case) !== d.use_case && <div className="text-xs text-muted">for {d.use_case}</div>}
                </td>
                <td className="px-3 py-2">
                  <Badge tone={d.golden && d.adopted ? "accent" : d.source === "golden_set" || d.golden ? "warn" : "ok"}>
                    {d.source === "golden_set" || (d.golden && !d.adopted) ? "Seed file" : kind(d)}
                  </Badge>
                </td>
                <td className="px-3 py-2">{d.records ?? "–"}</td>
                <td className="px-3 py-2 whitespace-nowrap">{d.source === "golden_set" ? "–" : (d.version ?? "–")}</td>
                <td className="px-3 py-2 text-xs text-muted whitespace-nowrap">
                  {d.source === "golden_set" ? "–" : `${fmt.when(d.updated)}${d.changed_by ? ` · ${d.changed_by}` : ""}`}
                </td>
                <td className="px-3 py-1.5">
                  <OpenButton name={label(d)} onClick={() => onOpen(d.name)} />
                </td>
              </tr>
            ))}
            {datasets && rows.length === 0 && (
              <tr>
                <td colSpan={7}>
                  <Empty>
                    No golden datasets match. {cases.length || kinds.length || q ? "Clear the filters, or " : ""}create one with Upload
                    sample.
                  </Empty>
                </td>
              </tr>
            )}
          </tbody>
        </table>
        {page.control}
      </Card>
    </div>
  );
}
