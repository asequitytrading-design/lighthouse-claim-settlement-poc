import { useAccess, UserMenu } from "./Access";
import { PanelLeftClose, PanelLeftOpen, Sparkles } from "lucide-react";
import { BarChart3, BookMarked, Bot, Building2, ChevronDown, ChevronRight, ClipboardCheck, Cpu, Database, FlaskConical, GitBranch, Home, Layers, Library, Loader2, Moon, Network, ShieldCheck, Settings, Stethoscope, Sun, SquareTerminal, Wand2 } from "lucide-react";
import { useEffect, useState } from "react";
import { api, forMe } from "../api";

// Left panel (docs/spec-workspace-v2.md, Track A): Workspace / Build / Operate, a footer with the
// Admin group (Access & roles, Environments, Developer guide, Doctor). The logo, the sidebar toggle and
// the signed-in person live in the fixed top header (TopBar, X-13). "soon" pages are roadmap
// previews (ComingSoon). Agents are not listed one by one: the Agents page is the way into every
// registered agent (ADR-026), and each agent's conversations are listed next to its chat.
export type View =
  | "home" | "doctor" | "agents" | "usecases"
  | "registry" | "playground" | "datasets" | "evals" | "review" | "scorers"
  | "models" | "gateway" | "observability"
  | "cli" | "access" | "organizations" | "environments" | "studio";

// Feature switches (config/features.yaml, ADR-027): the API reports them in /api/health and the
// UI hides what is off. Unknown (health not loaded or unreachable) means everything is shown.
export type Features = Record<string, boolean>;
export const FEATURE_OF: Record<View, string> = {
  home: "home", agents: "agents", usecases: "usecases", studio: "usecases", registry: "registry", playground: "playground",
  datasets: "datasets", evals: "evals", review: "review", scorers: "scorers", models: "models", gateway: "gateway",
  observability: "observability", cli: "cli_guide", doctor: "doctor", access: "access", organizations: "access", environments: "roadmap",
};
export const featureOn = (features: Features | null | undefined, view: View): boolean =>
  !features || features[FEATURE_OF[view]] !== false;
// Pages that only work with one permission (ADR-028): hidden from people whose role lacks it.
export const PERMISSION_OF: Partial<Record<View, string>> = { playground: "playground.run" };

type Item = { id: View; label: string; icon: any; soon?: boolean };
export const GROUPS: { label: string; items: Item[] }[] = [
  { label: "Workspace", items: [
    { id: "home", label: "Home", icon: Home },
    { id: "agents", label: "Agent Registry", icon: Bot },
    { id: "usecases", label: "Use cases", icon: Layers },
  ] },
  { label: "Build", items: [
    { id: "playground", label: "Playground", icon: Wand2 },
    { id: "registry", label: "Prompt Registry", icon: BookMarked },
    { id: "review", label: "Review & Publish", icon: ClipboardCheck },
    { id: "evals", label: "Evaluations", icon: FlaskConical },
    { id: "datasets", label: "Datasets", icon: Database },
    { id: "scorers", label: "Prompt & Model Scorer", icon: Library, soon: true },
  ] },
  { label: "Operate", items: [
    { id: "models", label: "Model Management", icon: Cpu },
    { id: "gateway", label: "AI Gateway", icon: Network },
    { id: "observability", label: "Observability", icon: BarChart3 },
  ] },
];
const ADMIN: Item[] = [
  { id: "access", label: "Access & roles", icon: ShieldCheck },
  { id: "organizations", label: "Organizations", icon: Building2 },
  { id: "environments", label: "Environments", icon: GitBranch, soon: true },
  { id: "cli", label: "Developer guide", icon: SquareTerminal },
  { id: "doctor", label: "Doctor", icon: Stethoscope },   // setup and access checks
];
export const ALL_ITEMS: Item[] = [...GROUPS.flatMap((g) => g.items), ...ADMIN];

type Props = {
  view: View; onView: (v: View) => void;
  theme: "light" | "dark"; onTheme: () => void; health: Record<string, any> | null;
  collapsed: boolean; onCollapse: () => void; runningEvals: number;
};

// Versions the signed-in person may approve or publish (AC13); reloaded when the page changes.
function useToDecide(view: View): number {
  const { me, can } = useAccess();
  const decides = !!me?.signed_in && (can("prompt.version.approve") || can("prompt.version.publish"));
  const [n, setN] = useState(0);
  useEffect(() => {
    if (!decides) { setN(0); return; }
    let live = true;
    api.reviewQueue().then((q) => { if (live) setN(forMe(q.pending).length + forMe(q.approved).length); })
                     .catch(() => { if (live) setN(0); });
    return () => { live = false; };
  }, [decides, view, me?.active_org?.org_id]);
  return n;
}

function loadAdminOpen(): boolean {
  try { return localStorage.getItem("lh-admin-open") === "1"; } catch { return false; }
}

export default function Sidebar(p: Props) {
  const features = p.health?.features as Features | undefined;
  const { can } = useAccess();
  const allowed = (v: View) => featureOn(features, v) && (!PERMISSION_OF[v] || can(PERMISSION_OF[v]!));
  const groups = GROUPS.map((g) => ({ ...g, items: g.items.filter((i) => allowed(i.id)) })).filter((g) => g.items.length > 0);
  const admin = ADMIN.filter((i) => featureOn(features, i.id));
  const ok = p.health?.workspace_auth === "ok";
  const local = String(p.health?.profile ?? "").startsWith("local");   // local stack: Kong + local Postgres
  const dot = <span className={`h-2 w-2 rounded-full shrink-0 ${p.health == null ? "bg-muted" : ok ? "bg-ok" : "bg-bad"}`} />;
  const healthTitle = p.health ? JSON.stringify(p.health, null, 1) : "checking";
  const [adminOpen, setAdminOpen] = useState<boolean>(() => loadAdminOpen() || ADMIN.some((a) => a.id === p.view));
  const toggleAdmin = () => setAdminOpen((o) => { try { localStorage.setItem("lh-admin-open", o ? "0" : "1"); } catch { /* ignore */ } return !o; });
  const open = (id: View) => p.onView(id);
  const running = (id: View) => id === "evals" && p.runningEvals > 0;
  const toDecide = useToDecide(p.view);                                   // AC13: versions waiting for this person
  const count = (id: View) => (id === "review" ? toDecide : 0);
  const active = (id: View) => p.view === id || (id === "usecases" && p.view === "studio");   // the studio is an action on Use cases

  if (p.collapsed) {
    const railButton = ({ id, label, icon: Icon, soon }: Item) => (
      <button key={id} onClick={() => open(id)} title={running(id) ? `${label} (${p.runningEvals} running)` : soon ? `${label} (coming soon)` : label}
              className={`relative h-9 w-9 grid place-items-center rounded-lg transition ${active(id) ? "bg-sunken text-ink" : "text-muted hover:bg-sunken hover:text-ink"}`}>
        <Icon size={17} />
        {running(id) && <span className="absolute top-1 right-1 h-2 w-2 rounded-full bg-accent animate-pulse" />}
        {count(id) > 0 && <span className="absolute top-0.5 right-0.5 min-w-[14px] h-[14px] px-0.5 rounded-full bg-warn text-[9px] leading-[14px] text-white text-center">{count(id)}</span>}
        {soon && <span className="absolute bottom-1 right-1 h-1.5 w-1.5 rounded-full bg-warn" />}
      </button>
    );
    return (
      <aside className="w-14 shrink-0 border-r border-line bg-panel flex flex-col items-center py-3 gap-1 transition-all overflow-y-auto scrollbar-thin">
        {groups.map((g) => (
          <div key={g.label} className="flex flex-col items-center gap-1" title={g.label}>
            <div className="h-px w-8 bg-line my-1" />
            {g.items.map(railButton)}
          </div>
        ))}
        <div className="flex-1" />
        <div className="h-px w-8 bg-line my-1" />
        {admin.map(railButton)}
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
      {count(id) > 0 && <span className="ml-auto text-[11px] leading-none px-1.5 py-1 rounded-full bg-warn/15 text-warn whitespace-nowrap" title="Waiting for your decision">{count(id)}</span>}
      {soon && <span className="ml-auto text-[10px] leading-none px-1.5 py-1 rounded bg-warn/15 text-warn">soon</span>}
    </button>
  );

  return (
    <aside className="w-64 shrink-0 border-r border-line bg-panel flex flex-col transition-all">
      <div className="flex-1 min-h-0 overflow-y-auto scrollbar-thin pt-1">
        <nav className="px-3">
          {groups.map((g) => (
            <div key={g.label} className="mt-2">
              <div className="px-3 pt-2 pb-1 text-[11px] font-semibold uppercase tracking-wide text-muted">{g.label}</div>
              <div className="space-y-0.5">
                {g.items.map(navButton)}
              </div>
            </div>
          ))}
        </nav>
      </div>
      {admin.length > 0 && <div className="border-t border-line px-3 py-2 space-y-0.5">
        <button onClick={toggleAdmin} aria-expanded={adminOpen}
                className="w-full flex items-center gap-2.5 rounded-lg px-3 py-1.5 text-sm text-muted hover:bg-sunken hover:text-ink">
          <Settings size={16} className="shrink-0" /> Admin
          <span className="ml-auto">{adminOpen ? <ChevronDown size={14} /> : <ChevronRight size={14} />}</span>
        </button>
        {adminOpen && <div className="pl-3">{admin.map(navButton)}</div>}
      </div>}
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

/** Fixed top header (X-13): sidebar toggle, Lighthouse logo and caption on the left, the signed-in
 *  person and organization (account menu) on the right. Pages scroll below it. */
export function TopBar({ collapsed, onCollapse }: { collapsed: boolean; onCollapse: () => void }) {
  return (
    <header className="h-14 shrink-0 border-b border-line bg-panel flex items-center gap-2 px-3 z-40">
      <button onClick={onCollapse} title={collapsed ? "Expand sidebar ( [ )" : "Collapse sidebar ( [ )"} aria-label="Toggle sidebar"
              className="h-9 w-9 grid place-items-center rounded-lg text-muted hover:bg-sunken hover:text-ink">
        {collapsed ? <PanelLeftOpen size={17} /> : <PanelLeftClose size={17} />}
      </button>
      <div className="h-8 w-8 rounded-lg bg-accent/15 text-accent grid place-items-center"><Sparkles size={16} /></div>
      <div className="min-w-0">
        <div className="font-semibold leading-tight">Lighthouse</div>
        <div className="text-xs text-muted leading-tight">Agentic Platform</div>
      </div>
      <div className="ml-auto"><UserMenu collapsed={false} placement="header" /></div>
    </header>
  );
}
