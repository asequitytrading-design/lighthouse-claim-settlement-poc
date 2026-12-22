import { Mark, PRODUCT } from "../brand";
import { useAccess, UserMenu } from "./Access";
import { PanelLeftClose, PanelLeftOpen } from "lucide-react";
import {
  Activity as ActivityIcon,
  BarChart3,
  BookMarked,
  Bot,
  Building2,
  Gauge,
  ChevronRight,
  ClipboardCheck,
  Cpu,
  Database,
  FlaskConical,
  GitBranch,
  Home,
  Layers,
  Library,
  Loader2,
  Moon,
  Network,
  ShieldCheck,
  Settings,
  Stethoscope,
  Store,
  Sun,
  SquareTerminal,
  Wand2,
} from "lucide-react";
import { ReactNode, useEffect, useRef, useState } from "react";
import { api, forMe } from "../api";

// Left panel (docs/spec-workspace-v2.md, Track A): Workspace / Build / Operate, a footer with the
// Admin overlay menu (Access & roles, Organizations; admins only, X-14). The logo, the sidebar toggle and
// the signed-in person live in the fixed top header (TopBar, X-13). "soon" pages are roadmap
// previews (ComingSoon). Agents are not listed one by one: the Agents page is the way into every
// registered agent (ADR-026), and each agent's conversations are listed next to its chat.
export type View =
  | "home"
  | "activity"
  | "doctor"
  | "agents"
  | "agentsold"
  | "marketplace"
  | "usecases"
  | "registry"
  | "playground"
  | "datasets"
  | "evals"
  | "review"
  | "scorers"
  | "models"
  | "gateway"
  | "observability"
  | "cli"
  | "access"
  | "organizations"
  | "joblimits"
  | "environments";

// Feature switches (config/features.yaml, ADR-027): the API reports them in /api/bootstrap (useAccess().features,
// PF4) and the UI hides what is off. Unknown (the start call failed) means everything is shown.
export type Features = Record<string, boolean>;
export const FEATURE_OF: Record<View, string> = {
  home: "home",
  activity: "activity",
  agents: "agents",
  agentsold: "agents_old",
  marketplace: "agent_marketplace",
  usecases: "usecases",
  registry: "registry",
  playground: "playground",
  datasets: "datasets",
  evals: "evals",
  review: "review",
  scorers: "scorers",
  models: "models",
  gateway: "gateway",
  observability: "observability",
  cli: "cli_guide",
  doctor: "doctor",
  access: "access",
  organizations: "access",
  joblimits: "activity",
  environments: "roadmap",
};
export const featureOn = (features: Features | null | undefined, view: View): boolean => !features || features[FEATURE_OF[view]] !== false;
// Pages that need a permission (ADR-028): hidden from people whose role holds none of the listed ones,
// and opening them by URL falls back to Home. Admin pages need an admin permission (X-14).
export const PERMISSION_OF: Partial<Record<View, string | string[]>> = {
  playground: "playground.run",
  access: ["org.member.manage", "org.settings.manage", "access.audit.view"],
  organizations: ["org.manage", "org.create"],
  joblimits: "jobs.limits.manage",
  doctor: "doctor.run",
  activity: "job.view",
};
export const permits = (can: (p: string) => boolean, view: View): boolean => {
  const need = PERMISSION_OF[view];
  return !need || (Array.isArray(need) ? need.some(can) : can(need));
};

type Item = { id: View; label: string; icon: any; soon?: boolean };
export const GROUPS: { label: string; items: Item[] }[] = [
  {
    label: "Workspace",
    items: [
      { id: "home", label: "Home", icon: Home },
      { id: "marketplace", label: "Agent Registry", icon: Store }, // every agent with its prompt; create, edit, delete
      { id: "usecases", label: "Use cases", icon: Layers },
      { id: "activity", label: "Activity", icon: ActivityIcon }, // background jobs (Q5)
    ],
  },
  {
    label: "Build",
    items: [
      { id: "playground", label: "Playground", icon: Wand2 },
      { id: "registry", label: "Prompt Registry", icon: BookMarked },
      { id: "review", label: "Review & Publish", icon: ClipboardCheck },
      { id: "evals", label: "Evaluations", icon: FlaskConical },
      { id: "datasets", label: "Golden Datasets", icon: Database },
      { id: "scorers", label: "Prompt Scorers", icon: Library },
    ],
  },
  {
    label: "Operate",
    items: [
      { id: "models", label: "Model Management", icon: Cpu },
      { id: "gateway", label: "AI Gateway", icon: Network },
      { id: "observability", label: "Observability", icon: BarChart3 },
      { id: "cli", label: "Developer guide", icon: SquareTerminal },
    ],
  },
];
// The Admin overlay menu (X-14): only for people holding an admin permission.
const ADMIN: Item[] = [
  { id: "access", label: "Access & roles", icon: ShieldCheck },
  { id: "organizations", label: "Organizations", icon: Building2 },
  { id: "joblimits", label: "Job limits", icon: Gauge }, // superadmins (X-68)
];
// Reachable by URL only, not listed in the panel (X-14): the Doctor (setup checks, also notebook 07 and
// `lighthouse platform doctor`), the Environments preview, and the earlier Agents page ("Agent Registry
// Old", feature agents_old): a read-only list nothing else depends on. An agent's chat (view "agents",
// #agents/<agent>) is opened from the Agent Registry and Home, and belongs to feature "agents".
const UNLISTED: Item[] = [
  { id: "agentsold", label: "Agent Registry Old", icon: Bot },
  { id: "doctor", label: "Doctor", icon: Stethoscope },
  { id: "environments", label: "Environments", icon: GitBranch, soon: true },
];
export const ALL_ITEMS: Item[] = [...GROUPS.flatMap((g) => g.items), ...ADMIN, ...UNLISTED];

type Props = {
  view: View;
  onView: (v: View) => void;
  theme: "light" | "dark";
  onTheme: () => void;
  health: Record<string, any> | null;
  collapsed: boolean;
  onCollapse: () => void;
  runningEvals: number;
};

// Versions the signed-in person may approve or publish (AC13); reloaded when the page changes.
function useToDecide(view: View): number {
  const { me, can } = useAccess();
  const decides = !!me?.signed_in && (can("prompt.version.approve") || can("prompt.version.publish"));
  const [n, setN] = useState(0);
  useEffect(() => {
    if (!decides) {
      setN(0);
      return;
    }
    let live = true;
    api
      .reviewQueue()
      .then((q) => {
        if (live) setN(forMe(q.pending).length + forMe(q.approved).length);
      })
      .catch(() => {
        if (live) setN(0);
      });
    return () => {
      live = false;
    };
  }, [decides, view, me?.active_org?.org_id]);
  return n;
}

// Admin as an overlay menu (X-14): one entry in the panel footer; the menu opens beside the panel and
// closes on a choice, a click outside or Escape.
function AdminMenu({ items, view, onOpen, collapsed }: { items: Item[]; view: View; onOpen: (v: View) => void; collapsed: boolean }) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false);
    };
    const esc = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false);
    };
    document.addEventListener("mousedown", close);
    document.addEventListener("keydown", esc);
    return () => {
      document.removeEventListener("mousedown", close);
      document.removeEventListener("keydown", esc);
    };
  }, [open]);
  const here = items.some((i) => i.id === view);
  return (
    <div ref={ref} className="relative">
      <button
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        title="Admin"
        className={
          collapsed
            ? `h-9 w-9 grid place-items-center rounded-lg transition ${here || open ? "bg-selected text-accent" : "text-muted hover:bg-sunken hover:text-ink"}`
            : `w-full flex items-center gap-2.5 rounded-lg px-3 py-1.5 text-sm transition ${here || open ? "bg-selected font-semibold text-accent" : "text-muted hover:bg-sunken hover:text-ink"}`
        }
      >
        <Settings size={collapsed ? 17 : 16} className="shrink-0" />
        {!collapsed && (
          <>
            Admin
            <ChevronRight size={14} className="ml-auto" />
          </>
        )}
      </button>
      {open && (
        <div className="absolute left-full bottom-0 ml-2 w-56 rounded-xl border border-line bg-panel shadow-lg p-1.5 z-50">
          <div className="px-2.5 pt-1 pb-1.5 text-xs font-semibold uppercase tracking-wide text-muted">Admin</div>
          {items.map(({ id, label, icon: Icon }) => (
            <button
              key={id}
              onClick={() => {
                setOpen(false);
                onOpen(id);
              }}
              className={`w-full flex items-center gap-2.5 rounded-lg px-2.5 py-1.5 text-sm text-left ${view === id ? "bg-selected font-semibold text-accent" : "text-muted hover:bg-sunken hover:text-ink"}`}
            >
              <Icon size={16} className="shrink-0" /> {label}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

export default function Sidebar(p: Props) {
  const { can, features, profile } = useAccess();
  const allowed = (v: View) => featureOn(features, v) && permits(can, v);
  const groups = GROUPS.map((g) => ({ ...g, items: g.items.filter((i) => allowed(i.id)) })).filter((g) => g.items.length > 0);
  const admin = ADMIN.filter((i) => allowed(i.id));
  const ok = p.health?.workspace_auth === "ok";
  const local = String(profile ?? p.health?.profile ?? "").startsWith("local"); // local stack: Kong + local Postgres
  const dot = <span className={`h-2 w-2 rounded-full shrink-0 ${p.health == null ? "bg-muted" : ok ? "bg-ok" : "bg-bad"}`} />;
  const healthTitle = p.health ? JSON.stringify(p.health, null, 1) : "checking";
  const open = (id: View) => p.onView(id);
  const running = (id: View) => id === "evals" && p.runningEvals > 0;
  const toDecide = useToDecide(p.view); // AC13: versions waiting for this person
  const count = (id: View) => (id === "review" ? toDecide : 0);
  const active = (id: View) => p.view === id || (id === "marketplace" && p.view === "agents"); // an agent's chat is opened from the Agent Registry

  if (p.collapsed) {
    const railButton = ({ id, label, icon: Icon, soon }: Item) => (
      <button
        key={id}
        onClick={() => open(id)}
        aria-current={active(id) ? "page" : undefined}
        aria-label={count(id) > 0 ? `${label}, ${count(id)} waiting for you` : label}
        title={running(id) ? `${label} (${p.runningEvals} running)` : soon ? `${label} (coming soon)` : label}
        className={`relative h-9 w-9 grid place-items-center rounded-lg transition ${active(id) ? "bg-selected text-accent" : "text-muted hover:bg-sunken hover:text-ink"}`}
      >
        <Icon size={17} />
        {running(id) && <span className="absolute top-1 right-1 h-2 w-2 rounded-full bg-accent animate-pulse" />}
        {count(id) > 0 && (
          <span className="absolute top-0.5 right-0.5 min-w-[14px] h-[14px] px-0.5 rounded-full bg-warn text-xs leading-[14px] text-on-accent text-center">
            {count(id)}
          </span>
        )}
        {soon && <span className="absolute bottom-1 right-1 h-1.5 w-1.5 rounded-full bg-warn" />}
      </button>
    );
    return (
      <aside
        aria-label="Navigation"
        className="w-14 shrink-0 border-r border-line bg-panel flex flex-col items-center py-3 gap-1 transition-all overflow-y-auto scrollbar-thin"
      >
        <nav aria-label="Pages">
          {groups.map((g) => (
            <div key={g.label} className="flex flex-col items-center gap-1" title={g.label}>
              <div className="h-px w-8 bg-line my-1" />
              {g.items.map(railButton)}
            </div>
          ))}
        </nav>
        <div className="flex-1" />
        {admin.length > 0 && (
          <>
            <div className="h-px w-8 bg-line my-1" />
            <AdminMenu items={admin} view={p.view} onOpen={open} collapsed />
          </>
        )}
        <span title={healthTitle} role="img" aria-label={ok ? "Connected" : "Not connected"} className="h-9 w-9 grid place-items-center">
          {dot}
        </span>
        <button
          onClick={p.onTheme}
          className="h-9 w-9 grid place-items-center rounded-lg text-muted hover:bg-sunken"
          title="Toggle theme"
          aria-label="Toggle theme"
        >
          {p.theme === "dark" ? <Sun size={15} /> : <Moon size={15} />}
        </button>
      </aside>
    );
  }

  const navButton = ({ id, label, icon: Icon, soon }: Item) => (
    <button
      key={id}
      onClick={() => open(id)}
      aria-current={active(id) ? "page" : undefined}
      className={`w-full flex items-center gap-2.5 rounded-lg px-3 py-1.5 text-sm transition ${
        active(id) ? "bg-selected font-semibold text-accent" : "text-muted hover:bg-sunken hover:text-ink"
      }`}
    >
      <Icon size={16} className="shrink-0" /> <span className="truncate">{label}</span>
      {running(id) && (
        <span className="ml-auto inline-flex items-center gap-1 text-xs text-accent whitespace-nowrap">
          <Loader2 size={11} className="animate-spin" />
          {p.runningEvals} running
        </span>
      )}
      {count(id) > 0 && (
        <span
          className="ml-auto text-xs leading-none px-1.5 py-1 rounded-full bg-warn/15 text-warn whitespace-nowrap"
          title="Waiting for your decision"
        >
          {count(id)}
        </span>
      )}
      {soon && <span className="ml-auto text-xs leading-none px-1.5 py-1 rounded bg-warn/15 text-warn">soon</span>}
    </button>
  );

  return (
    <aside
      aria-label="Navigation"
      className="w-64 shrink-0 max-[900px]:absolute max-[900px]:inset-y-0 max-[900px]:left-0 max-[900px]:z-30 max-[900px]:shadow-2xl border-r border-line bg-panel flex flex-col transition-all"
    >
      <div className="flex-1 min-h-0 overflow-y-auto scrollbar-thin pt-1">
        <nav aria-label="Pages" className="px-3">
          {groups.map((g) => (
            <div key={g.label} className="mt-2">
              <div className="px-3 pt-2 pb-1 text-xs font-bold uppercase tracking-wide text-accent">{g.label}</div>
              <div className="space-y-0.5">{g.items.map(navButton)}</div>
            </div>
          ))}
        </nav>
      </div>
      {admin.length > 0 && (
        <div className="border-t border-line px-3 py-2">
          <AdminMenu items={admin} view={p.view} onOpen={open} collapsed={false} />
        </div>
      )}
      <div className="border-t border-line px-4 py-3 flex items-center justify-between text-xs text-muted">
        <span className="flex items-center gap-1.5" title={healthTitle}>
          {dot}
          {p.health == null ? "Checking…" : ok ? (local ? "Local stack connected" : "Databricks connected") : "Not connected"}
        </span>
        <button onClick={p.onTheme} className="p-1.5 rounded-md hover:bg-sunken" title="Toggle theme" aria-label="Toggle theme">
          {p.theme === "dark" ? <Sun size={15} /> : <Moon size={15} />}
        </button>
      </div>
    </aside>
  );
}

/** Fixed top header (X-13): sidebar toggle, the product's mark and name on the left, the signed-in
 *  person and organization (account menu) on the right. Pages scroll below it. */
export function TopBar({ collapsed, onCollapse, tray }: { collapsed: boolean; onCollapse: () => void; tray?: ReactNode }) {
  return (
    <header className="h-14 shrink-0 border-b border-line bg-panel flex items-center gap-2 px-3 z-40">
      <button
        onClick={onCollapse}
        title={collapsed ? "Expand sidebar ( [ )" : "Collapse sidebar ( [ )"}
        aria-label="Toggle sidebar"
        className="h-9 w-9 grid place-items-center rounded-lg text-muted hover:bg-sunken hover:text-ink"
      >
        {collapsed ? <PanelLeftOpen size={17} /> : <PanelLeftClose size={17} />}
      </button>
      <Mark className="h-8 w-8 shrink-0" />
      <div className="min-w-0">
        <div className="font-semibold leading-tight text-accent">{PRODUCT}</div>
        <div className="text-xs text-muted leading-tight">Agentic Platform</div>
      </div>
      <div className="ml-auto flex items-center gap-1">
        {tray /* the Activity tray (Q5): running count, the last finished jobs, Open Activity */}
        <UserMenu collapsed={false} placement="header" />
      </div>
    </header>
  );
}
