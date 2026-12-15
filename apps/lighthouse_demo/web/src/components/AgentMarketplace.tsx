// Agent Registry Marketplace (feature agent_marketplace): every agent in the Agent Registry (tables agent,
// agent_version, agent_tool) as a catalog, with the one prompt each agent runs. The list comes from the
// registry tables at once; each agent's prompt is read from the Prompt Registry on its own call, which the
// API cuts off after LIGHTHOUSE_PROMPT_LOOKUP_TIMEOUT seconds, so a slow or stopped MLflow never blocks
// the page. Agents come from config/evals/<use case>.yaml (`agent:`) or are created here: "New agent",
// and "Edit" / "Delete" on an agent (AgentEditor.tsx; the API checks agent.create / agent.edit).
// #marketplace/<agent> opens one agent's details.
import { ReactNode, useCallback, useEffect, useMemo, useState } from "react";
import { BookMarked, Bot, Check, Copy, FileSearch, FileText, LayoutGrid, Library, List, ListChecks, Loader2, MessageSquare, Pencil, Plus,
         Layers, Search, ShieldCheck, Store, Trash2, Workflow, Wrench } from "lucide-react";
import { AgentPrompt, api, MarketplaceAgent } from "../api";
import { useAccess } from "./Access";
import { AgentEditor, DeleteAgent } from "./AgentEditor";
import Page, { Card } from "./Page";
import { Badge, btn, Empty, ErrorNotice, KeyValues, Modal, usePagination } from "./ui";
import { featureOn, type Features, type View } from "./Sidebar";

type Go = (view: View, parts?: string[]) => void;
type PromptState = { loading: true } | { loading: false; prompt: AgentPrompt | null; error: string | null };
const ver = (v: string | number | null | undefined) => (v == null ? "–" : /^\d+$/.test(String(v)) ? `v${v}` : String(v));
const statusTone = (s: string) => (s === "live" ? "ok" : s === "paused" ? "warn" : s === "retired" ? "bad" : "muted");
const riskTone = (r: string | null) => (r === "high" ? "bad" : r === "medium" ? "warn" : r === "low" ? "ok" : "muted");
const th = "text-left font-medium px-3 py-2 whitespace-nowrap";
const td = "px-3 py-2 align-top";
type Layout = "list" | "tiles";
const LAYOUT_KEY = "lighthouse.marketplace.layout";                 // the person's last choice; list by default
const savedLayout = (): Layout => { try { return localStorage.getItem(LAYOUT_KEY) === "tiles" ? "tiles" : "list"; } catch { return "list"; } };
const TYPE_ICONS: Record<string, typeof Bot> = { assistant: Bot, workflow: Workflow, extractor: FileSearch, knowledge: Library, reviewer: ListChecks };

/** Each agent's prompt from the Prompt Registry, loaded once per agent (failures are kept per agent). */
function usePrompts(agents: MarketplaceAgent[] | undefined) {
  const [prompts, setPrompts] = useState<Record<string, PromptState>>({});
  useEffect(() => {
    if (!agents) return;
    let live = true;
    const pending = agents.filter((a) => a.prompt);
    setPrompts(Object.fromEntries(pending.map((a) => [a.id, { loading: true } as PromptState])));
    for (const a of pending) {
      api.marketplacePrompt(a.id)
        .then((r) => ({ loading: false as const, prompt: r.prompt, error: r.error?.detail ?? null }))
        .catch(() => ({ loading: false as const, prompt: null, error: "The prompt could not be loaded." }))
        .then((state) => { if (live) setPrompts((p) => ({ ...p, [a.id]: state })); });
    }
    return () => { live = false; };
  }, [agents]);
  return prompts;
}

export default function AgentMarketplace({ route, onRoute, go, features }: {
  route: string[]; onRoute: (parts: string[]) => void; go: Go; features?: Features | null;
}) {
  const [data, setData] = useState<Awaited<ReturnType<typeof api.marketplace>> | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [query, setQuery] = useState("");
  const [type, setType] = useState("all");
  const [layout, setLayoutState] = useState<Layout>(savedLayout);
  const setLayout = (l: Layout) => { setLayoutState(l); try { localStorage.setItem(LAYOUT_KEY, l); } catch { /* private mode */ } };
  const [editor, setEditor] = useState<{ agent: MarketplaceAgent | null } | null>(null);   // agent null: new
  const [deleting, setDeleting] = useState<MarketplaceAgent | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const { me, can, canOwn } = useAccess();
  const load = useCallback(() => {
    let live = true;
    api.marketplace().then((d) => { if (live) { setData(d); setError(null); } }).catch((e) => { if (live) setError(e); });
    return () => { live = false; };
  }, []);
  useEffect(() => load(), [load]);
  const prompts = usePrompts(data?.agents);
  const canCreate = can("agent.create");
  const canEdit = (a: MarketplaceAgent) => can("agent.edit") || (canOwn("agent.edit") && !!me?.principal && a.owner_principal_id === me.principal.principal_id);
  const types = ["all", ...Array.from(new Set((data?.agents ?? []).map((a) => a.agent_type)))];
  const writable = data?.registry.source === "registry";
  /** Delete: shown wherever Edit is; disabled (with the reason) for the registry's default agent. */
  const deleteOf = (a: MarketplaceAgent) => (canEdit(a) && writable
    ? { onDelete: a.is_default ? undefined : () => setDeleting(a),
        deleteNote: a.is_default ? "The default agent cannot be deleted; set its status to retired instead" : undefined }
    : {});
  const saved = (message: string, open?: string) => { setEditor(null); setDeleting(null); setNotice(message); load(); onRoute(open ? [open] : []); };

  const agents = useMemo(() => (data?.agents ?? []).filter((a) => {
    const q = query.trim().toLowerCase();
    const text = `${a.id} ${a.name} ${a.summary} ${a.use_case_id ?? ""} ${a.owner_team ?? ""} ${a.prompt?.short_name ?? ""}`.toLowerCase();
    return (type === "all" || a.agent_type === type) && (!q || text.includes(q));
  }), [data, query, type]);
  const paged = usePagination(agents, [query, type]);          // ADR-022: 10 per page by default; search and type reset to page 1
  const selected = data?.agents.find((a) => a.id === route[0]) ?? null;
  const isPublished = (a: MarketplaceAgent) => { const st = prompts[a.id]; return !!(st && !st.loading && !st.error && st.prompt?.published_version); };
  const stats = {
    total: data?.agents.length ?? 0,
    live: data?.agents.filter((a) => a.status === "live").length ?? 0,
    prompts: new Set((data?.agents ?? []).map((a) => a.prompt?.short_name).filter(Boolean)).size,
    published: new Set((data?.agents ?? []).filter(isPublished).map((a) => a.prompt?.short_name)).size,   // distinct prompts
    pending: Object.values(prompts).some((p) => p.loading),
  };
  const shared = Object.entries(data?.shared_prompts ?? {});
  const links = { agents: featureOn(features, "agents"), registry: featureOn(features, "registry"), usecases: featureOn(features, "usecases") };

  return (
    <Page title="Agent Registry"
          subtitle="Every registered agent with what it is made of and the one prompt it runs. Agents prepare work for a human; none decides a claim."
          actions={canCreate && data?.registry.source === "registry" ? <button onClick={() => setEditor({ agent: null })} className={btn.primary}><Plus size={14} /> New agent</button> : undefined}>
      <ErrorNotice error={error} />
      {notice && (
        <div className="rounded-xl border border-ok/40 bg-ok/10 px-4 py-2.5 mb-4 text-sm flex items-start gap-2">
          <Check size={15} className="text-ok shrink-0 mt-0.5" /><span className="flex-1">{notice}</span>
          <button onClick={() => setNotice(null)} className={btn.link}>Dismiss</button>
        </div>
      )}
      {data == null && error == null && <Card className="p-4 text-sm text-muted">Loading the marketplace…</Card>}
      {data?.registry.source === "built-in" && (
        <div className="rounded-xl border border-warn/40 bg-warn/10 px-4 py-2.5 mb-4 text-sm">{data.registry.detail}</div>
      )}
      {shared.length > 0 && (
        <div className="rounded-xl border border-bad/40 bg-bad/10 px-4 py-2.5 mb-4 text-sm">
          An agent and its prompt are one to one, but {shared.map(([p, ids]) => `${p} is used by ${ids.join(", ")}`).join("; ")}.
        </div>
      )}

      {data && (
        <>
          <div className="grid grid-cols-3 gap-3 mb-4">
            <Stat label="Agents" value={stats.total} />
            <Stat label="Live" value={stats.live} />
            <Stat label="Prompts published" value={stats.pending ? <Loader2 size={18} className="animate-spin text-muted" /> : `${stats.published} of ${stats.prompts}`} />
          </div>
          <div className="flex flex-wrap items-center gap-3 mb-4">
            <div className="relative w-full max-w-sm">
              <Search size={14} className="absolute left-2.5 top-1/2 -translate-y-1/2 text-muted" />
              <input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search by agent, use case, owner or prompt"
                     className="w-full rounded-lg border border-line bg-panel pl-8 pr-3 py-1.5 text-sm outline-none focus:border-accent/60" />
            </div>
            <div className="flex gap-1 rounded-lg border border-line p-0.5 text-sm">
              {types.map((t) => (
                <button key={t} onClick={() => setType(t)}
                        className={`px-2.5 py-1 rounded-md capitalize ${type === t ? "bg-sunken font-medium text-ink" : "text-muted hover:text-ink"}`}>{t}</button>
              ))}
            </div>
            <span className="text-sm text-muted">{agents.length} of {data.agents.length} agents</span>
            <div className="ml-auto flex gap-1 rounded-lg border border-line p-0.5 text-sm" role="group" aria-label="View">
              {([["list", List, "List"], ["tiles", LayoutGrid, "Tiles"]] as const).map(([l, Icon, label]) => (
                <button key={l} onClick={() => setLayout(l)} aria-pressed={layout === l} title={`${label} view`}
                        className={`px-2.5 py-1 rounded-md inline-flex items-center gap-1.5 ${layout === l ? "bg-sunken font-medium text-ink" : "text-muted hover:text-ink"}`}>
                  <Icon size={14} /> {label}</button>
              ))}
            </div>
          </div>
        </>
      )}

      {layout === "tiles" ? (
        <>
          <div className="grid md:grid-cols-2 xl:grid-cols-3 gap-4">
            {paged.visible.map((a) => <AgentTile key={a.id} agent={a} prompt={prompts[a.id]} onOpen={() => onRoute([a.id])}
                                          onEdit={canEdit(a) && writable ? () => setEditor({ agent: a }) : undefined} {...deleteOf(a)} />)}
          </div>
          {agents.length > 0 && <Card className="mt-4">{paged.control}</Card>}
        </>
      ) : agents.length > 0 && (
        <Card className="overflow-hidden">
          <div className="overflow-x-auto scrollbar-thin"><table className="w-full text-sm">
            <thead className="text-xs text-muted bg-sunken/60"><tr>
              <th className={th}>Agent</th><th className={th}>Type</th><th className={th}>Status</th><th className={th}>Version</th>
              <th className={th}>Risk</th><th className={th}>Use case</th><th className={th}>Owner team</th><th className={th}>Prompt</th>
              <th className={th}>Tools</th><th className={`${th} text-right`}>Actions</th>
            </tr></thead>
            <tbody>{paged.visible.map((a) => (
              <AgentRow key={a.id} agent={a} prompt={prompts[a.id]} onOpen={() => onRoute([a.id])}
                        onEdit={canEdit(a) && writable ? () => setEditor({ agent: a }) : undefined} {...deleteOf(a)} />
            ))}</tbody>
          </table></div>
          {paged.control}
        </Card>
      )}
      {data && data.agents.length > 0 && agents.length === 0 && <Empty>No agent matches the search.</Empty>}
      {data && data.agents.length === 0 && <Empty>No agent is registered yet.</Empty>}
      <div className="text-xs text-muted mt-4">
        Agents come from the Agent Registry tables: created here, or configured in <code>config/evals/&lt;use case&gt;.yaml</code>{" "}
        (<code>agent:</code>), one prompt per agent. Prompt versions and text come from the Prompt Registry.
      </div>

      {route[0] && data && !selected && (
        <div className="rounded-xl border border-warn/40 bg-warn/10 px-4 py-2.5 mt-4 text-sm">
          No agent {route[0]} is registered. <button onClick={() => onRoute([])} className={btn.link}>Show all agents</button>
        </div>
      )}
      {selected && !editor && !deleting && (
        <AgentDetail agent={selected} prompt={prompts[selected.id]} go={go} links={links} onClose={() => onRoute([])}
                     onEdit={canEdit(selected) && writable ? () => setEditor({ agent: selected }) : undefined} {...deleteOf(selected)} />
      )}
      {editor && <AgentEditor agent={editor.agent} onClose={() => setEditor(null)} onSaved={(id, message) => saved(message, id)} />}
      {deleting && <DeleteAgent agent={deleting} onClose={() => setDeleting(null)} onDeleted={(message) => saved(message)} />}
    </Page>
  );
}

function Stat({ label, value }: { label: string; value: ReactNode }) {
  return <Card className="px-4 py-3"><div className="text-xs text-muted">{label}</div><div className="text-xl font-semibold mt-0.5">{value}</div></Card>;
}

function PromptBadge({ state }: { state: PromptState | undefined }) {
  if (!state || state.loading) return <Badge><Loader2 size={11} className="animate-spin" /> checking</Badge>;
  if (state.error) return <Badge tone="warn" title={state.error}>registry unavailable</Badge>;
  if (state.prompt && state.prompt.registered === false) return <Badge tone="warn">not registered here</Badge>;
  if (state.prompt?.published_version) return <Badge tone="accent">published {ver(state.prompt.published_version)}</Badge>;
  return <Badge tone="warn">not published</Badge>;
}

function DeleteButton({ onDelete, note, className = "" }: { onDelete?: () => void; note?: string; className?: string }) {
  if (!onDelete && !note) return null;
  return <button onClick={onDelete} disabled={!onDelete} title={note ?? "Delete this agent"} className={`${btn.secondary} text-bad ${className}`}><Trash2 size={14} /> Delete</button>;
}

function AgentRow({ agent: a, prompt, onOpen, onEdit, onDelete, deleteNote }: { agent: MarketplaceAgent; prompt: PromptState | undefined;
  onOpen: () => void; onEdit?: () => void; onDelete?: () => void; deleteNote?: string }) {
  const Icon = TYPE_ICONS[a.agent_type] ?? Bot;
  return (
    <tr className="border-t border-line hover:bg-sunken/40">
      <td className={td}>
        <button onClick={onOpen} className="flex items-start gap-2 text-left min-w-[12rem]">
          <span className="h-7 w-7 rounded-md bg-accent/15 text-accent grid place-items-center shrink-0 mt-0.5"><Icon size={14} /></span>
          <span className="min-w-0"><span className="font-medium hover:underline block">{a.name}</span>
            <code className="text-[11px] text-muted break-all">{a.id}</code></span>
        </button>
      </td>
      <td className={`${td} whitespace-nowrap`}>{a.agent_type}</td>
      <td className={td}><span className="flex flex-wrap gap-1"><Badge tone={statusTone(a.status)}>{a.status}</Badge>{a.is_default && <Badge tone="accent">default</Badge>}</span></td>
      <td className={`${td} whitespace-nowrap`}>{ver(a.current_version)}</td>
      <td className={td}>{a.risk_tier ? <Badge tone={riskTone(a.risk_tier)}>{a.risk_tier}</Badge> : "–"}</td>
      <td className={`${td} whitespace-nowrap`}>{a.use_case_id ?? "–"}</td>
      <td className={`${td} whitespace-nowrap`}>{a.owner_team ?? "–"}</td>
      <td className={td}>
        {a.prompt ? (
          <div className="min-w-[10rem]"><span className="font-medium" title={a.prompt.name}>{a.prompt.short_name}</span>
            <span className="text-xs text-muted"> @{a.prompt.alias}</span>
            <div className="mt-0.5"><PromptBadge state={prompt} /></div></div>
        ) : <span className="text-warn">none</span>}
      </td>
      <td className={`${td} tabular-nums`}>{a.tools.length}</td>
      <td className={td}>
        <div className="flex justify-end gap-1.5">
          <button onClick={onOpen} className={btn.secondary}>View</button>
          {onEdit && <button onClick={onEdit} className={btn.secondary}><Pencil size={14} /> Edit</button>}
          <DeleteButton onDelete={onDelete} note={deleteNote} />
        </div>
      </td>
    </tr>
  );
}

function AgentTile({ agent: a, prompt, onOpen, onEdit, onDelete, deleteNote }: { agent: MarketplaceAgent; prompt: PromptState | undefined;
  onOpen: () => void; onEdit?: () => void; onDelete?: () => void; deleteNote?: string }) {
  const Icon = TYPE_ICONS[a.agent_type] ?? Bot;
  return (
    <Card className="p-4 flex flex-col">
      <div className="flex items-start gap-3">
        <div className="h-10 w-10 rounded-lg bg-accent/15 text-accent grid place-items-center shrink-0"><Icon size={19} /></div>
        <div className="min-w-0 flex-1">
          <div className="font-semibold truncate" title={a.name}>{a.name}</div>
          <code className="text-[11px] text-muted break-all">{a.id}</code>
        </div>
        <div className="flex flex-col items-end gap-1">
          <Badge tone={statusTone(a.status)}>{a.status}</Badge>
          {a.is_default && <Badge tone="accent">default</Badge>}
        </div>
      </div>
      <div className="text-sm text-muted mt-3 line-clamp-3">{a.summary || "No description."}</div>
      <div className="flex flex-wrap gap-1.5 mt-3">
        <Badge>{a.agent_type}</Badge>
        <Badge>version {ver(a.current_version)}</Badge>
        {a.risk_tier && <Badge tone={riskTone(a.risk_tier)}>{a.risk_tier} risk</Badge>}
        <Badge><Wrench size={11} />{a.tools.length} {a.tools.length === 1 ? "tool" : "tools"}</Badge>
      </div>
      <div className="mt-3 rounded-lg bg-sunken/60 px-3 py-2 text-sm">
        <div className="text-[11px] text-muted flex items-center gap-1"><FileText size={11} /> Prompt</div>
        {a.prompt ? (
          <div className="flex items-center gap-2 min-w-0">
            <span className="font-medium truncate" title={a.prompt.name}>{a.prompt.short_name}</span>
            <span className="text-xs text-muted shrink-0">@{a.prompt.alias}</span>
            <span className="ml-auto shrink-0"><PromptBadge state={prompt} /></span>
          </div>
        ) : <div className="text-warn">No current version, so no prompt</div>}
        {a.prompt && a.prompt.shared_with.length > 0 && <div className="text-[11px] text-bad mt-1">Also used by {a.prompt.shared_with.join(", ")}</div>}
      </div>
      <div className="grid grid-cols-2 gap-2 mt-2 text-xs">
        <div className="min-w-0 truncate"><span className="text-muted">Use case </span>{a.use_case_id ?? "–"}</div>
        <div className="min-w-0 truncate"><span className="text-muted">Owner </span>{a.owner_team ?? "–"}</div>
      </div>
      <div className="flex-1" />
      <div className="flex justify-end gap-2 mt-4">
        <DeleteButton onDelete={onDelete} note={deleteNote} className="mr-auto" />
        {onEdit && <button onClick={onEdit} className={btn.secondary}><Pencil size={14} /> Edit</button>}
        <button onClick={onOpen} className={btn.secondary}>View details</button>
      </div>
    </Card>
  );
}

function AgentDetail({ agent: a, prompt, go, links, onClose, onEdit, onDelete, deleteNote }: {
  agent: MarketplaceAgent; prompt: PromptState | undefined; go: Go; links: { agents: boolean; registry: boolean; usecases: boolean }; onClose: () => void;
  onEdit?: () => void; onDelete?: () => void; deleteNote?: string;
}) {
  const ref = a.prompt;
  const failed = prompt && !prompt.loading ? prompt.error : null;     // registry slow or unreachable
  const p = prompt && !prompt.loading && !failed ? prompt.prompt : null;
  const openPrompt = () => ref && go("registry", [encodeURIComponent(ref.name), ...(p?.shown_version ? [p.shown_version] : [])]);
  return (
    <Modal wide title={<span className="flex items-center gap-2">{a.name} <Badge tone={statusTone(a.status)}>{a.status}</Badge></span>}
           subtitle={<code>{a.id}</code>} onClose={onClose}
           footer={<>
             <DeleteButton onDelete={onDelete} note={deleteNote} className="mr-auto" />
             {onEdit && <button onClick={onEdit} className={btn.secondary}><Pencil size={14} /> Edit agent</button>}
             {ref && <button onClick={openPrompt} disabled={!links.registry}
                             title={links.registry ? "Open this prompt in the Prompt Registry" : "The Prompt Registry tab is switched off"}
                             className={btn.secondary}><BookMarked size={14} /> Open in Prompt Registry</button>}
             {a.opens_in === "use_case"
               ? <button onClick={() => go("usecases")} disabled={!links.usecases}
                         title={links.usecases ? "Open a use case, then Draft with the studio" : "The Use cases tab is switched off"}
                         className={btn.primary}><Layers size={14} /> Open use cases</button>
               : <button onClick={() => go("agents", [a.id])} disabled={!a.runnable || !links.agents}
                     title={!links.agents ? "Agent chat is switched off (feature agents)" : a.runnable ? `Open ${a.name}` : "No runtime for this agent in this app"}
                     className={btn.primary}><MessageSquare size={14} /> Open agent</button>}
           </>}>
      <div className="text-sm text-muted mb-4">{a.summary || "No description."}</div>
      <div className="grid lg:grid-cols-2 gap-5">
        <section className="min-w-0">
          <h3 className="text-sm font-semibold mb-2 flex items-center gap-1.5"><Store size={14} /> Agent</h3>
          <KeyValues rows={[
            ["Agent ID", <code>{a.id}</code>],
            ["Name", a.name],
            ["Type", a.agent_type],
            ["Status", a.status],
            ["Current version", <>{ver(a.current_version)}{a.version_status ? ` (${a.version_status})` : ""}</>],
            ["Use case", a.use_case_id ?? "–"],
            ["Owner team", a.owner_team ?? "–"],
            ["Risk tier", a.risk_tier ?? "–"],
            ["Runtime", <code className="text-xs break-all">{a.runtime}</code>],
            ["Interface", a.interface],
            ["Model", <>{a.default_model} <span className="text-xs text-muted">({a.model_source})</span>
              {!a.default_model_routed && <span className="text-xs text-warn"> · not routed in this environment</span>}</>],
            ["Judge model", a.judge_model ?? "–"],
            ["Evaluation spec", a.eval_spec ?? "–"],
            ["Runs in this app", a.opens_in === "use_case" ? "yes, on the Use cases page" : a.runnable ? "yes" : "no (listed only)"],
            ...(a.version_notes ? [["Notes", a.version_notes] as [string, ReactNode]] : []),
          ]} />
        </section>
        <section className="min-w-0">
          <h3 className="text-sm font-semibold mb-2 flex items-center gap-1.5"><FileText size={14} /> Prompt (one per agent)</h3>
          {!ref && <div className="text-sm text-warn">This agent has no current version, so it names no prompt.</div>}
          {ref && (
            <>
              <KeyValues rows={[
                ["Prompt", <code className="text-xs break-all">{ref.name}</code>],
                ["Alias it runs", <>@{ref.alias}{p?.alias_version ? ` → ${ver(p.alias_version)}` : ""}</>],
                ["Published version", p ? (p.published_version ? ver(p.published_version) : "none") : "–"],
                ["Versions", p?.versions ? `${p.versions} (latest ${ver(p.latest_version)})` : "–"],
                ...(p?.variables?.length ? [["Variables", <span className="flex flex-wrap gap-1">{p.variables.map((v) => <Badge key={v}>{`{{${v}}}`}</Badge>)}</span>] as [string, ReactNode]] : []),
              ]} />
              {ref.shared_with.length > 0 && (
                <div className="text-sm text-bad mt-2">Also used by {ref.shared_with.join(", ")}: an agent and its prompt should be one to one.</div>
              )}
              <div className="mt-3">
                {(!prompt || prompt.loading) && <div className="text-sm text-muted flex items-center gap-2"><Loader2 size={14} className="animate-spin" /> Reading the Prompt Registry…</div>}
                {failed && <div className="rounded-lg border border-warn/40 bg-warn/10 px-3 py-2 text-sm">{failed} The template is not shown.</div>}
                {p && (p.template != null
                  ? <TemplateBlock label={`Template, ${ver(p.shown_version)} (${p.shown_status})${p.alias_version ? "" : " – the alias points to no version; latest shown"}${p.commit_message ? `: ${p.commit_message}` : ""}`} text={p.template} />
                  : <div className="rounded-lg border border-line px-3 py-2 text-sm text-muted">This prompt is not registered in this environment's Prompt Registry yet.</div>)}
              </div>
            </>
          )}
        </section>
      </div>

      {a.tools.length > 0 && (
        <section className="mt-5">
          <h3 className="text-sm font-semibold mb-2 flex items-center gap-1.5"><Wrench size={14} /> Tools</h3>
          <div className="overflow-x-auto scrollbar-thin rounded-lg border border-line"><table className="w-full text-sm">
            <thead className="text-xs text-muted bg-sunken/60"><tr><th className={th}>Tool</th><th className={th}>What it does</th><th className={th}>Kind</th><th className={th}>Needs</th><th className={th}>State</th></tr></thead>
            <tbody>{a.tools.map((t) => (
              <tr key={t.name} className="border-t border-line">
                <td className={`${td} whitespace-nowrap`}><div className="font-medium">{t.label}</div><code className="text-[11px] text-muted">{t.name}</code></td>
                <td className={td}>{t.purpose}</td>
                <td className={`${td} text-muted whitespace-nowrap`}>{t.backend_kind}</td>
                <td className={`${td} text-muted whitespace-nowrap`}>{t.requires}</td>
                <td className={td}><Badge tone={t.enabled ? "ok" : "muted"}>{t.enabled ? "on" : "off"}</Badge>
                  {t.note && <div className="text-[11px] text-muted mt-0.5 max-w-[14rem]">{t.note}</div>}</td>
              </tr>
            ))}</tbody>
          </table></div>
        </section>
      )}
      {a.guardrails.length > 0 && (
        <section className="mt-5">
          <h3 className="text-sm font-semibold mb-2 flex items-center gap-1.5"><ShieldCheck size={14} /> Guardrails</h3>
          <ul className="space-y-1.5 text-sm">{a.guardrails.map((g) => <li key={g} className="flex gap-2"><Check size={14} className="text-ok shrink-0 mt-0.5" />{g}</li>)}</ul>
        </section>
      )}
    </Modal>
  );
}

/** A prompt template: wrapped (templates are long single paragraphs), scrolls when tall, copy button. */
function TemplateBlock({ label, text }: { label: string; text: string }) {
  const [copied, setCopied] = useState(false);
  const copy = () => navigator.clipboard?.writeText(text).then(() => { setCopied(true); setTimeout(() => setCopied(false), 1500); }).catch(() => {});
  return (
    <div>
      <div className="flex items-start gap-2 mb-1">
        <div className="text-xs text-muted flex-1">{label}</div>
        <button onClick={copy} title="Copy the template" className="p-1 rounded-md border border-line text-muted hover:text-ink shrink-0">
          {copied ? <Check size={13} className="text-ok" /> : <Copy size={13} />}
        </button>
      </div>
      <pre className="bg-sunken rounded-lg p-3 text-xs font-mono whitespace-pre-wrap break-words max-h-80 overflow-y-auto scrollbar-thin">{text}</pre>
    </div>
  );
}
