import { BarChart3, BookMarked, Bot, FlaskConical, GitBranch, Library, Loader2, MessageSquare, Moon, PanelLeftClose, PanelLeftOpen, Plus, ShieldCheck, Sparkles, Sun, SquareTerminal, Trash2, Wand2 } from "lucide-react";

export type View = "playground" | "chat" | "registry" | "evals" | "dashboard" | "cli" | "studio" | "scorers" | "agents" | "access" | "environments";

export const NAV: { id: View; label: string; icon: any }[] = [
  { id: "playground", label: "Playground", icon: Wand2 },
  { id: "chat", label: "Claims Copilot", icon: MessageSquare },
  { id: "registry", label: "Prompt Registry", icon: BookMarked },
  { id: "evals", label: "Evaluations", icon: FlaskConical },
  { id: "dashboard", label: "Dashboard", icon: BarChart3 },
];
const HELP: { id: View; label: string; icon: any } = { id: "cli", label: "Developer CLI", icon: SquareTerminal };
// Roadmap pages (coming soon): the broader framework, shown with a work-in-progress banner
export const ROADMAP: { id: View; label: string; icon: any }[] = [
  { id: "studio", label: "Use case studio", icon: Sparkles },
  { id: "scorers", label: "Scorer library", icon: Library },
  { id: "agents", label: "Agents", icon: Bot },
  { id: "access", label: "Access & roles", icon: ShieldCheck },
  { id: "environments", label: "Environments", icon: GitBranch },
];

type Props = {
  view: View; onView: (v: View) => void;
  sessions: { session_id: string; title: string }[]; activeSession: string | null;
  onSelect: (id: string) => void; onNew: () => void; onDelete: (id: string) => void;
  theme: "light" | "dark"; onTheme: () => void; health: Record<string, string> | null;
  collapsed: boolean; onCollapse: () => void; runningEvals: number;
};

export default function Sidebar(p: Props) {
  const ok = p.health?.workspace_auth === "ok";
  const dot = <span className={`h-2 w-2 rounded-full shrink-0 ${p.health == null ? "bg-muted" : ok ? "bg-ok" : "bg-bad"}`} />;
  const healthTitle = p.health ? JSON.stringify(p.health, null, 1) : "checking";
  if (p.collapsed) {
    return (
      <aside className="w-14 shrink-0 border-r border-line bg-panel flex flex-col items-center py-3 gap-1 transition-all">
        <button onClick={p.onCollapse} title="Expand sidebar ( [ )" className="h-9 w-9 grid place-items-center rounded-lg text-muted hover:bg-sunken hover:text-ink"><PanelLeftOpen size={17} /></button>
        <button onClick={p.onNew} title="New copilot chat" className="h-9 w-9 grid place-items-center rounded-lg text-muted hover:bg-sunken hover:text-ink mt-1"><Plus size={17} /></button>
        <div className="h-px w-8 bg-line my-1" />
        {[...NAV, HELP, ...ROADMAP].map(({ id, label, icon: Icon }) => (
          <button key={id} onClick={() => p.onView(id)} title={id === "evals" && p.runningEvals ? `${label} (${p.runningEvals} running)` : ROADMAP.some((r) => r.id === id) ? `${label} (coming soon)` : label}
                  className={`relative h-9 w-9 grid place-items-center rounded-lg transition ${p.view === id ? "bg-sunken text-ink" : "text-muted hover:bg-sunken hover:text-ink"} ${id === "cli" ? "mt-2" : ""}`}>
            <Icon size={17} />
            {id === "evals" && p.runningEvals > 0 && <span className="absolute top-1 right-1 h-2 w-2 rounded-full bg-accent animate-pulse" />}
            {ROADMAP.some((r) => r.id === id) && <span className="absolute bottom-1 right-1 h-1.5 w-1.5 rounded-full bg-warn" />}
          </button>
        ))}
        <div className="flex-1" />
        <span title={healthTitle} className="h-9 w-9 grid place-items-center">{dot}</span>
        <button onClick={p.onTheme} className="h-9 w-9 grid place-items-center rounded-lg text-muted hover:bg-sunken" title="Toggle theme">
          {p.theme === "dark" ? <Sun size={15} /> : <Moon size={15} />}
        </button>
      </aside>
    );
  }
  return (
    <aside className="w-64 shrink-0 border-r border-line bg-panel flex flex-col transition-all">
      <div className="px-4 pt-4 pb-3 flex items-center gap-2">
        <div className="h-8 w-8 rounded-lg bg-accent/15 text-accent grid place-items-center"><Sparkles size={16} /></div>
        <div className="flex-1 min-w-0">
          <div className="font-semibold leading-tight">Lighthouse</div>
          <div className="text-xs text-muted leading-tight">AI platform demo · synthetic data</div>
        </div>
        <button onClick={p.onCollapse} title="Collapse sidebar ( [ )" className="p-1.5 rounded-md text-muted hover:bg-sunken hover:text-ink"><PanelLeftClose size={16} /></button>
      </div>
      <div className="px-3">
        <button onClick={p.onNew}
                className="w-full flex items-center gap-2 rounded-lg border border-line px-3 py-2 text-sm hover:bg-sunken transition">
          <Plus size={16} /> New copilot chat
        </button>
      </div>
      <nav className="px-3 mt-4 space-y-0.5">
        {NAV.map(({ id, label, icon: Icon }) => (
          <button key={id} onClick={() => p.onView(id)}
                  className={`w-full flex items-center gap-2.5 rounded-lg px-3 py-2 text-sm transition ${
                    p.view === id ? "bg-sunken font-medium" : "text-muted hover:bg-sunken hover:text-ink"}`}>
            <Icon size={16} /> {label}
            {id === "evals" && p.runningEvals > 0 && <span className="ml-auto inline-flex items-center gap-1 text-[11px] text-accent"><Loader2 size={11} className="animate-spin" />{p.runningEvals} running</span>}
          </button>
        ))}
        <button onClick={() => p.onView(HELP.id)}
                className={`w-full flex items-center gap-2.5 rounded-lg px-3 py-2 text-sm transition mt-2 ${p.view === "cli" ? "bg-sunken font-medium" : "text-muted hover:bg-sunken hover:text-ink"}`}>
          <HELP.icon size={16} /> {HELP.label}
        </button>
        <div className="px-3 pt-3 pb-1 text-[11px] uppercase tracking-wide text-muted">Roadmap</div>
        {ROADMAP.map(({ id, label, icon: Icon }) => (
          <button key={id} onClick={() => p.onView(id)}
                  className={`w-full flex items-center gap-2.5 rounded-lg px-3 py-1.5 text-sm transition ${p.view === id ? "bg-sunken font-medium" : "text-muted hover:bg-sunken hover:text-ink"}`}>
            <Icon size={15} /> {label}
            <span className="ml-auto text-[10px] px-1.5 py-0.5 rounded bg-warn/15 text-warn">soon</span>
          </button>
        ))}
      </nav>
      <div className="px-4 mt-5 mb-1 text-[11px] uppercase tracking-wide text-muted">Copilot conversations</div>
      <div className="flex-1 overflow-y-auto scrollbar-thin px-2">
        {p.sessions.length === 0 && <div className="px-2 py-1 text-sm text-muted">No copilot conversations yet</div>}
        {p.sessions.map((s) => (
          <div key={s.session_id}
               className={`group flex items-center rounded-lg ${p.activeSession === s.session_id && p.view === "chat" ? "bg-sunken" : "hover:bg-sunken"}`}>
            <button onClick={() => p.onSelect(s.session_id)} className="flex-1 min-w-0 text-left px-2 py-1.5 text-sm truncate">
              {s.title}
            </button>
            <button onClick={() => p.onDelete(s.session_id)} title="Delete"
                    className="opacity-0 group-hover:opacity-100 p-1.5 text-muted hover:text-bad"><Trash2 size={14} /></button>
          </div>
        ))}
      </div>
      <div className="border-t border-line px-4 py-3 flex items-center justify-between text-xs text-muted">
        <span className="flex items-center gap-1.5" title={healthTitle}>
          {dot}
          {p.health == null ? "Checking…" : ok ? "Databricks connected" : "Not connected"}
        </span>
        <button onClick={p.onTheme} className="p-1.5 rounded-md hover:bg-sunken" title="Toggle theme">
          {p.theme === "dark" ? <Sun size={15} /> : <Moon size={15} />}
        </button>
      </div>
    </aside>
  );
}
