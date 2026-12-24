// Model Management, Upgrade readiness, section 1 (MM2): who depends on a model. Choose a model (those with a notice
// first); score cards per kind; the list of what uses it, paged on the server, with a link to each thing. A person sees
// their own organization's things and the platform's defaults; the catalog's editors also see the count per organization.
// The Catalog refuses retiring for exactly the rows marked "Stops retiring".
import { useEffect, useMemo, useState } from "react";
import { Bot, Cog, FileText, Loader2, SlidersHorizontal } from "lucide-react";
import { api, DependentKind, ModelDependent, ModelDependents as Answer, ModelInfo } from "../api";
import { firstPick, KIND_LABEL, missingText, pickOrder, usedAs } from "../lib/modelDependents";
import { day, NoticeBadge } from "./ModelNotice";
import { Card } from "./Page";
import { Badge, Empty, ErrorNotice, InfoButton, OpenButton, Pagination, Stat, usePageState } from "./ui";
import type { View } from "./Sidebar";

type Go = (view: View, parts?: string[]) => void;
const th = "text-left font-medium px-3 py-2 whitespace-nowrap";
const td = "px-3 py-2 align-top";
const CARDS: [DependentKind, string, any][] = [
  ["agent", "Agents", Bot],
  ["configuration", "Saved configurations", SlidersHorizontal],
  ["published_prompt", "Published prompts", FileText],
  ["default", "Platform defaults", Cog],
];

/** Where a row opens: the agent, the use case's configurations, the prompt version, or the catalog. */
function opener(row: ModelDependent, go?: Go): (() => void) | null {
  if (!go) return null;
  if (row.kind === "agent") return () => go("marketplace", [row.id]);
  if (row.kind === "configuration" && row.use_case_id)
    return () => go("usecases", [encodeURIComponent(row.use_case_id!), "configurations"]);
  if (row.kind === "published_prompt" && !row.prompt_hidden)
    return () => go("registry", [encodeURIComponent(row.name), ...(row.version ? [row.version] : [])]);
  if (row.kind === "default") return () => go("models");
  return null;
}

/** ``model``: the one in the address (#models/upgrade/<key>), so it is still chosen after opening a row and coming back. */
export default function ModelDependents({ go, model: wanted, onModel }: { go?: Go; model?: string; onModel?: (key: string) => void }) {
  const [models, setModels] = useState<ModelInfo[] | null>(null);
  const [modelsError, setModelsError] = useState<unknown>(null);
  const [picked, setPicked] = useState<string | null>(null);
  const [kind, setKind] = useState<DependentKind | null>(null);
  const [answer, setAnswer] = useState<Answer | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [loading, setLoading] = useState(false);
  const [tick, setTick] = useState(0);
  const paging = usePageState([wanted, picked, kind]);

  useEffect(() => {
    let live = true;
    api
      .platformModels()
      .then((r) => live && setModels(r.models))
      .catch((e) => live && setModelsError(e));
    return () => {
      live = false;
    };
  }, [tick]);

  const ordered = useMemo(() => pickOrder(models ?? []), [models]);
  const chosen = firstPick(ordered, wanted ?? picked); // model keys need no encoding
  const model = ordered.find((m) => m.key === chosen) ?? null;

  useEffect(() => {
    if (!chosen) return;
    let live = true;
    setLoading(true);
    setError(null);
    api
      .modelDependents(chosen, { kind, limit: paging.size, offset: paging.offset })
      .then((r) => live && setAnswer(r))
      .catch((e) => live && setError(e))
      .finally(() => live && setLoading(false));
    return () => {
      live = false;
    };
  }, [chosen, kind, paging.size, paging.offset, tick]);

  const again = () => {
    setModelsError(null);
    setTick((t) => t + 1);
  };
  const shown = answer && answer.model_key === chosen ? answer : null;
  const gap = shown ? missingText(shown.missing) : null;

  return (
    <Card className="overflow-hidden">
      <div className="px-4 pt-3 pb-2 flex flex-wrap items-center gap-2">
        <span className="text-xs text-muted w-5">1</span>
        <h2 className="font-medium">Who depends on the model</h2>
        <InfoButton label="About this list">
          Agents, saved configurations, published prompts and platform defaults that use the model, for your organization. Rows marked{" "}
          <b>Stops retiring</b> are why the Catalog refuses to retire it. An upgrade replaces app chat models only: judges and embeddings
          models are listed with a note.
        </InfoButton>
        <label className="ml-auto inline-flex items-center gap-2 text-sm">
          <span className="text-muted">Model</span>
          <select
            value={chosen ?? ""}
            onChange={(e) => {
              setPicked(e.target.value);
              onModel?.(e.target.value);
              setKind(null);
            }}
            disabled={!ordered.length}
            className="rounded-lg border border-line bg-bg px-2 py-1 text-sm"
          >
            {ordered.map((m) => (
              <option key={m.key} value={m.key}>
                {m.key}
                {m.notice ? (m.notice.cutoff_on ? ` · ends ${day(m.notice.cutoff_on)}` : " · deprecated") : ""}
              </option>
            ))}
          </select>
        </label>
      </div>
      {modelsError != null && <ErrorNotice error={modelsError} onRetry={again} className="mx-4 mb-3" />}
      {models && !ordered.length && <Empty>No model is offered in the catalog.</Empty>}
      {model && (
        <div className="px-4 pb-3 text-sm flex flex-wrap items-center gap-2">
          <b>{model.key}</b>
          {model.catalog_service && <span className="text-muted">({model.catalog_service})</span>}
          {model.notice && <NoticeBadge notice={model.notice} />}
          {model.notice?.replacement_key && <span className="text-muted">replacement named: {model.notice.replacement_key}</span>}
        </div>
      )}
      {chosen && (
        <div className="px-4 pb-3 grid grid-cols-2 xl:grid-cols-4 gap-3">
          {CARDS.map(([k, label, icon]) => (
            <Stat
              key={k}
              label={label}
              icon={icon}
              value={shown ? shown.counts[k] : "–"}
              note={kind === k ? "Shown below · select again for all" : "Select to show only these"}
              tone={kind === k ? "accent" : undefined}
              onClick={() => setKind(kind === k ? null : k)}
            />
          ))}
        </div>
      )}
      {gap && (
        <div role="status" className="mx-4 mb-3 rounded-lg border border-warn/40 bg-warn/10 px-3 py-2 text-sm">
          {gap}{" "}
          <button onClick={again} className="underline underline-offset-2">
            Load again
          </button>
        </div>
      )}
      {shown?.by_org && shown.by_org.length > 0 && (
        <div className="px-4 pb-3 text-sm">
          <span className="text-muted">By organization: </span>
          {shown.by_org.map((o, i) => (
            <span key={o.org_id}>
              {i > 0 && " · "}
              {o.name ?? o.org_id} <b className="tabular-nums">{o.count}</b>
            </span>
          ))}
        </div>
      )}
      {error != null && <ErrorNotice error={error} onRetry={again} className="mx-4 mb-3" />}
      {chosen && !error && (
        <div className="overflow-x-auto scrollbar-thin" aria-busy={loading}>
          <table className="w-full text-sm">
            <caption className="sr-only">What uses {chosen}</caption>
            <thead className="text-xs text-muted">
              <tr>
                <th className={th}>Name</th>
                <th className={th}>Kind</th>
                <th className={th}>Uses it as</th>
                <th className={th}>Use case</th>
                <th className={th}>Organization</th>
                <th className={th}>Owner</th>
                <th className={th}>Upgrade</th>
                <th className={th}>Actions</th>
              </tr>
            </thead>
            <tbody>
              {shown?.rows.map((r) => {
                const open = opener(r, go);
                const hidden = r.kind === "published_prompt" && r.prompt_hidden;
                return (
                  <tr key={`${r.kind}:${r.id}:${r.org_id ?? ""}`} className="border-t border-line">
                    <td className={`${td} font-medium`}>
                      {hidden ? (
                        <Badge title="The prompt is not shared with you. Its owner can share it.">prompt not shared</Badge>
                      ) : (
                        r.name
                      )}
                      {r.version && r.kind !== "agent" && <span className="text-muted font-normal"> v{r.version}</span>}
                      {r.blocks_retire && (
                        <span className="ml-2">
                          <Badge tone="warn" title="The Catalog refuses to retire the model while this uses it">
                            Stops retiring
                          </Badge>
                        </span>
                      )}
                    </td>
                    <td className={`${td} whitespace-nowrap`}>{KIND_LABEL[r.kind] ?? r.kind}</td>
                    <td className={`${td} whitespace-nowrap`}>{usedAs(r.used_as)}</td>
                    <td className={td}>{r.use_case_id ?? <span className="text-muted">–</span>}</td>
                    <td className={td}>{r.org_name ?? <span className="text-muted">All organizations</span>}</td>
                    <td className={td}>{r.owner ?? <span className="text-muted">–</span>}</td>
                    <td className={td}>
                      {r.replaceable ? <Badge tone="ok">Can be replaced</Badge> : <span className="text-muted">{r.note}</span>}
                    </td>
                    <td className={td}>{open && <OpenButton name={r.name || KIND_LABEL[r.kind]} onClick={open} />}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          {loading && !shown && (
            <div className="px-4 py-3 text-sm text-muted inline-flex items-center gap-2">
              <Loader2 size={14} className="animate-spin" /> Looking for what uses {chosen}
            </div>
          )}
          {shown && shown.total === 0 && (
            <Empty>{kind ? `No ${KIND_LABEL[kind].toLowerCase()} of yours uses ${chosen}.` : `Nothing of yours uses ${chosen}.`}</Empty>
          )}
          {shown && (
            <Pagination total={shown.total} page={paging.page} size={paging.size} onPage={paging.setPage} onSize={paging.setSize} />
          )}
        </div>
      )}
    </Card>
  );
}
