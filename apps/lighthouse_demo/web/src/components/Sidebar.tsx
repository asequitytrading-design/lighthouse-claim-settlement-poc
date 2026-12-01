import { BarChart3, BookMarked, Bot, ChevronDown, ChevronRight, ClipboardCheck, Cpu, Database, FlaskConical, GitBranch, Home, Layers, Library, Loader2, MessageSquare, Moon, Network, PanelLeftClose, PanelLeftOpen, ShieldCheck, Settings, Sparkles, Stethoscope, Sun, SquareTerminal, Trash2, Wand2 } from "lucide-react";
import { useState } from "react";

// Left panel (docs/spec-workspace-v2.md, Track A): Workspace / Build / Operate, a footer with the
// developer guide and the Admin group. "soon" pages are roadmap previews (ComingSoon).
export type View =
  | "home" | "doctor" | "agents" | "chat" | "usecases"
  | "registry" | "playground" | "datasets" | "evals" | "review" | "scorers"
  | "models" | "gateway" | "observability"
  | "cli" | "access" | "environments" | "studio";

type Item = { id: View; label: string; icon: any; soon?: boolean; under?: View };   // under: shown nested below that item
export const GROUPS: { label: string; items: Item[] }[] = [
  { label: "Workspace", items: [
    { id: "home", label: "Home", icon: Home },
    { id: "agents", label: "Agents", icon: Bot },
    { id: "chat", label: "Claims Copilot", icon: MessageSquare },   // opens a new conversation; past ones are listed below
    { id: "usecases", label: "Use cases", icon: Layers },
  ] },
  { label: "Build", items: [
    { id: "registry", label: "Prompt Registry", icon: BookMarked },
    { id: "playground", label: "Playground", icon: Wand2 },
    { id: "datasets", label: "Datasets", icon: Database },
    { id: "evals", label: "Evaluations", icon: FlaskConical },
    { id: "review", label: "Review & publish", icon: ClipboardCheck },
    { id: "scorers", label: "Scorer library", icon: Library, soon: true },
  ] },
  { label: "Operate", items: [
    { id: "models", label: "Models", icon: Cpu },
    { id: "gateway", label: "AI Gateway", icon: Network },
    { id: "observability", label: "Observability", icon: BarChart3 },
  ] },
];
const HELP: Item = { id: "cli", label: "Developer guide", icon: SquareTerminal };
const ADMIN: Item[] = [
  { id: "access", label: "Access & roles", icon: ShieldCheck, soon: true },
  { id: "doctor", label: "Doctor", icon: Stethoscope, under: "access" },   // setup and access checks
  { id: "environments", label: "Environments", icon: GitBranch, soon: true },
];
export const ALL_ITEMS: Item[] = [...GROUPS.flatMap((g) => g.items), HELP, ...ADMIN];

type Props = {
  view: View; onView: (v: View) => void;
  sessions: { session_id: string; title: string }[]; activeSession: string | null;
  onSelect: (id: string) => void; onNew: () => void; onDelete: (id: string) => void;
  theme: "light" | "dark"; onTheme: () => void; health: Record<string, string> | null;
  collapsed: boolean; onCollapse: () => void; runningEvals: number;
};

function loadAdminOpen(): boolean {
  try { return localStorage.getItem("lh-admin-open") === "1"; } catch { return false; }
}

export default function Sidebar(p: Props) {
  const ok = p.health?.workspace_auth === "ok";
  const local = String(p.health?.profile ?? "").startsWith("local");   // local stack: Kong + local Postgres
  const dot = <span className={`h-2 w-2 rounded-full shrink-0 ${p.health == null ? "bg-muted" : ok ? "bg-ok" : "bg-bad"}`} />;
  const healthTitle = p.health ? JSON.stringify(p.health, null, 1) : "checking";
  const [adminOpen, setAdminOpen] = useState<boolean>(() => loadAdminOpen() || ADMIN.some((a) => a.id === p.view));
  const toggleAdmin = () => setAdminOpen((o) => { try { localStorage.setItem("lh-admin-open", o ? "0" : "1"); } catch { /* ignore */ } return !o; });
  const open = (id: View) => (id === "chat" ? p.onNew() : p.onView(id));
  const running = (id: View) => id === "evals" && p.runningEvals > 0;
  const active = (id: View) => p.view === id || (id === "usecases" && p.view === "studio");   // the studio is an action on Use cases

  if (p.collapsed) {
    const railButton = ({ id, label, icon: Icon, soon }: Item) => (
      <button key={id} onClick={() => open(id)} title={running(id) ? `${label} (${p.runningEvals} running)` : soon ? `${label} (coming soon)` : label}
              className={`relative h-9 w-9 grid place-items-center rounded-lg transition ${active(id) ? "bg-sunken text-ink" : "text-muted hover:bg-sunken hover:text-ink"}`}>
        <Icon size={17} />
        {running(id) && <span className="absolute top-1 right-1 h-2 w-2 rounded-full bg-accent animate-pulse" />}
        {soon && <span className="absolute bottom-1 right-1 h-1.5 w-1.5 rounded-full bg-warn" />}
      </button>
    );
    return (
      <aside className="w-14 shrink-0 border-r border-line bg-panel flex flex-col items-center py-3 gap-1 transition-all overflow-y-auto scrollbar-thin">
        <button onClick={p.onCollapse} title="Expand sidebar ( [ )" className="h-9 w-9 grid place-items-center rounded-lg text-muted hover:bg-sunken hover:text-ink"><PanelLeftOpen size={17} /></button>
        {GROUPS.map((g) => (
          <div key={g.label} className="flex flex-col items-center gap-1" title={g.label}>
            <div className="h-px w-8 bg-line my-1" />
            {g.items.map(railButton)}
          </div>
        ))}
        <div className="flex-1" />
        <div className="h-px w-8 bg-line my-1" />
        {railButton(HELP)}
        {ADMIN.map(railButton)}
        <span title={healthTitle} className="h-9 w-9 grid place-items-center">{dot}</span>
        <button onClick={p.onTheme} className="h-9 w-9 grid place-items-center rounded-lg text-muted hover:bg-sunken" title="Toggle theme">
          {p.theme === "dark" ? <Sun size={15} /> : <Moon size={15} />}
        </button>
      </aside>
    );
  }

  const navButton = ({ id, label, icon: Icon, soon }: Item) => (
    <button key={id} onClick={() => open(id)} aria-current={active(id) ? "page" : undefined}
            className={`w-full flex items-center gap-2.5 rounded-lg px-3 py-1.5 text-sm transition ${
              active(id) ? "bg-sunken font-medium text-ink" : "text-muted hover:bg-sunken hover:text-ink"}`}>
      <Icon size={16} className="shrink-0" /> <span className="truncate">{label}</span>
      {running(id) && <span className="ml-auto inline-flex items-center gap-1 text-[11px] text-accent whitespace-nowrap"><Loader2 size={11} className="animate-spin" />{p.runningEvals} running</span>}
      {soon && <span className="ml-auto text-[10px] leading-none px-1.5 py-1 rounded bg-warn/15 text-warn">soon</span>}
    </button>
  );

  const conversations = (
    <div className="ml-6 pl-2 border-l border-line">
      {p.sessions.length === 0 && <div className="px-2 py-1 text-xs text-muted">No conversations yet</div>}
      {p.sessions.map((s) => (
        <div key={s.session_id}
             className={`group flex items-center rounded-lg ${p.activeSession === s.session_id && p.view === "chat" ? "bg-sunken" : "hover:bg-sunken"}`}>
          <button onClick={() => p.onSelect(s.session_id)} title={s.title} className="flex-1 min-w-0 text-left px-2 py-1 text-xs truncate">
            {s.title}
          </button>
          <button onClick={() => p.onDelete(s.session_id)} title="Delete"
                  className="opacity-0 group-hover:opacity-100 p-1 text-muted hover:text-bad"><Trash2 size={12} /></button>
        </div>
      ))}
    </div>
  );

  return (
    <aside className="w-64 shrink-0 border-r border-line bg-panel flex flex-col transition-all">
      <div className="px-4 pt-4 pb-2 flex items-center gap-2">
        <div className="h-8 w-8 rounded-lg bg-accent/15 text-accent grid place-items-center"><Sparkles size={16} /></div>
        <div className="flex-1 min-w-0">
          <div className="font-semibold leading-tight">Lighthouse</div>
          <div className="text-xs text-muted leading-tight">Agentic Platform</div>
        </div>
        <button onClick={p.onCollapse} title="Collapse sidebar ( [ )" className="p-1.5 rounded-md text-muted hover:bg-sunken hover:text-ink"><PanelLeftClose size={16} /></button>
      </div>
      <div className="flex-1 min-h-0 overflow-y-auto scrollbar-thin">
        <nav className="px-3">
          {GROUPS.map((g) => (
            <div key={g.label} className="mt-2">
              <div className="px-3 pt-2 pb-1 text-[11px] font-semibold uppercase tracking-wide text-muted">{g.label}</div>
              <div className="space-y-0.5">
                {g.items.map((it) => (
                  <div key={it.id}>
                    {navButton(it)}
                    {it.id === "chat" && conversations}
                  </div>
                ))}
              </div>
            </div>
          ))}
        </nav>
      </div>
      <div className="border-t border-line px-3 py-2 space-y-0.5">
        {navButton(HELP)}
        <button onClick={toggleAdmin} aria-expanded={adminOpen}
                className="w-full flex items-center gap-2.5 rounded-lg px-3 py-1.5 text-sm text-muted hover:bg-sunken hover:text-ink">
          <Settings size={16} className="shrink-0" /> Admin
          <span className="ml-auto">{adminOpen ? <ChevronDown size={14} /> : <ChevronRight size={14} />}</span>
        </button>
        {adminOpen && <div className="pl-3">{ADMIN.map((it) => it.under
          ? <div key={it.id} className="ml-6 pl-2 border-l border-line">{navButton(it)}</div>
          : navButton(it))}</div>}
      </div>
      <div className="border-t border-line px-4 py-3 flex items-center justify-between text-xs text-muted">
        <span className="flex items-center gap-1.5" title={healthTitle}>
          {dot}
          {p.health == null ? "Checking…" : ok ? (local ? "Local stack connected" : "Databricks connected") : "Not connected"}
        </span>
        <button onClick={p.onTheme} className="p-1.5 rounded-md hover:bg-sunken" title="Toggle theme">
          {p.theme === "dark" ? <Sun size={15} /> : <Moon size={15} />}
        </button>
      </div>
    </aside>
  );
}
