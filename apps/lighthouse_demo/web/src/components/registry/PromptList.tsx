import { RowButton } from "../a11y";
import { useState } from "react";
import { useAccess } from "../Access";
import { Archive, Copy, Loader2, Pencil, Plus, Share2 } from "lucide-react";
import { api, fmt, PromptSummary, PromptVersions } from "../../api";
import Page, { Card } from "../Page";
import { Badge, btn, Empty, ErrorNotice, IconButton, Stat, StatusFilter, statusTone, usePagination } from "../ui";
import { useJobs } from "../EvalJobs";
import { AccessBadge, CloneDialog, ShareDialog } from "../PromptSharing";
import { PROMPT_VIEWS } from "./shared";
import { RetireVersionsDialog } from "./RetireVersionsDialog";
import { NewVersionDialog } from "./NewVersionDialog";
import { NewPromptDialog } from "./NewPromptDialog";
import { usePromptList } from "./usePrompts";

export function PromptList({ onOpen }: { onOpen: (name: string, version?: string) => void }) {
  const { prompts, filters, seesAll, error, setError, reload } = usePromptList();
  const [creating, setCreating] = useState(false);
  const [filter, setFilter] = useState("");
  const [view, setView] = useState<string | null>(null);
  const [whose, setWhose] = useState<"all" | "mine" | "shared">("all");
  const [sharing, setSharing] = useState<string | null>(null);
  const [cloning, setCloning] = useState<PromptSummary | null>(null);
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
