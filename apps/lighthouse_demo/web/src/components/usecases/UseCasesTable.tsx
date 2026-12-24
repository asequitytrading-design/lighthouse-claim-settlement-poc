import { RowButton } from "../a11y";
import { head } from "../a11y";
import { useState } from "react";
import { Archive, Loader2, Pencil, Plus, Search } from "lucide-react";
import { api, Experiment, fmt, UseCaseLifecycle, UseCaseList } from "../../api";
import { useAccess } from "../Access";
import { Card } from "../Page";
import { ConfirmDialog } from "../Confirm";
import { NewPromptDialog } from "../PromptRegistry";
import { Badge, btn, Empty, ErrorNotice, IconButton, LifecycleBadge, MlflowLink, StatusFilter, usePagination, Verdict } from "../ui";
import { UseCaseGroup, byUseCase, ViewProps, STATUS_VIEWS } from "./shared";

export function UseCasesTable({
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
