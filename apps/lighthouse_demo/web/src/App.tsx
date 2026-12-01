import type React from "react";
import { useCallback, useEffect, useState } from "react";
import { api, Model } from "./api";
import Sidebar, { ALL_ITEMS, View } from "./components/Sidebar";
import ChatView from "./components/ChatView";
import Playground from "./components/Playground";
import PromptRegistry from "./components/PromptRegistry";
import Dashboard from "./components/Dashboard";
import Evals, { DatasetsPage, UseCasesPage } from "./components/Evals";
import CliGuide from "./components/CliGuide";
import ReviewQueue from "./components/ReviewQueue";
import Home from "./components/Home";
import DoctorPage from "./components/DoctorPage";
import PageBoundary from "./components/PageBoundary";
import { AgentsPage, GatewayPage, ModelsPage } from "./components/PlatformPages";
import ComingSoon, { ROADMAP_VIEWS, RoadmapView } from "./components/ComingSoon";
import { JobsProvider, useJobs } from "./components/EvalJobs";

function initialTheme(): "light" | "dark" {
  try {
    const saved = localStorage.getItem("lh-theme");
    if (saved === "light" || saved === "dark") return saved;
  } catch { /* storage unavailable */ }
  return window.matchMedia?.("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

// Hash routes: #<view>[/<sub>/<sub>...], e.g. #registry/<prompt>/<version>/<run>, #evals/<run>, #datasets/<name>, #chat/<session>
const VIEWS: View[] = [...ALL_ITEMS.map((i) => i.id), "studio"];
// Links from before the grouped left panel (Track A) keep working.
const REDIRECTS: [string, string][] = [["#evals/usecases", "#usecases"], ["#evals/datasets", "#datasets"], ["#dashboard", "#observability"]];
function redirectOldHash() {
  const h = window.location.hash;
  for (const [from, to] of REDIRECTS) {
    if (h === from || h.startsWith(from + "/")) { window.history.replaceState(null, "", to + h.slice(from.length)); return; }
  }
}
redirectOldHash();
const viewFromHash = (): View => (VIEWS.find((v) => window.location.hash.split("/")[0] === `#${v}`) ?? (window.location.hash ? "chat" : "home"));   // no hash: Home
const subFromHash = (): string[] => window.location.hash.split("/").slice(1).filter(Boolean);
const sessionFromHash = (): string | null => (window.location.hash.startsWith("#chat/") ? window.location.hash.slice(6) : null);

export default function App() {
  const [view, setViewState] = useState<View>(viewFromHash);
  const [sub, setSub] = useState<string[]>(() => (viewFromHash() === "chat" ? [] : subFromHash()));
  const go = (v: View, parts: string[] = []) => {
    setViewState(v); setSub(parts);
    window.history.pushState(null, "", `#${[v, ...parts].join("/")}`);
  };
  const setView = (v: View) => go(v);
  useEffect(() => {
    const onPop = () => { redirectOldHash(); const v = viewFromHash(); setViewState(v); if (v !== "chat") setSub(subFromHash()); else setSessionIdState(sessionFromHash()); };
    window.addEventListener("popstate", onPop);
    window.addEventListener("hashchange", onPop);
    return () => { window.removeEventListener("popstate", onPop); window.removeEventListener("hashchange", onPop); };
  }, []);
  const [theme, setTheme] = useState<"light" | "dark">(initialTheme);
  const [models, setModels] = useState<Model[]>([]);
  const [sessions, setSessions] = useState<{ session_id: string; title: string; updated_at: string }[]>([]);
  const [sessionId, setSessionIdState] = useState<string | null>(sessionFromHash);
  const setSessionId = (id: string | null) => {
    setSessionIdState(id);
    window.history.replaceState(null, "", id ? `#chat/${id}` : "#chat");
  };
  const [health, setHealth] = useState<Record<string, string> | null>(null);
  const [collapsed, setCollapsed] = useState<boolean>(() => { try { return localStorage.getItem("lh-sidebar") === "collapsed"; } catch { return false; } });
  const toggleSidebar = useCallback(() => setCollapsed((c) => {
    try { localStorage.setItem("lh-sidebar", c ? "open" : "collapsed"); } catch { /* ignore */ }
    return !c;
  }), []);
  useEffect(() => {   // "[" toggles the sidebar (not while typing)
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement;
      if (e.key === "[" && !e.metaKey && !e.ctrlKey && !["INPUT", "TEXTAREA", "SELECT"].includes(t.tagName) && !t.isContentEditable) toggleSidebar();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [toggleSidebar]);

  useEffect(() => {
    document.documentElement.classList.toggle("dark", theme === "dark");
    try { localStorage.setItem("lh-theme", theme); } catch { /* ignore */ }
  }, [theme]);

  const refreshSessions = useCallback(() => { api.sessions().then(setSessions).catch(() => setSessions([])); }, []);
  useEffect(() => {
    api.models().then(setModels).catch(() => setModels([]));
    api.health().then(setHealth).catch(() => setHealth({ workspace_auth: "unreachable" }));
    refreshSessions();
  }, [refreshSessions]);

  return (
    <JobsProvider nav={{ openRun: (id) => go("evals", id ? [id] : []), review: (name, version, run) => go("registry", [encodeURIComponent(name), version, run]) }}>
    <div className="flex h-full">
      <SidebarWithJobs
        view={view} onView={setView} sessions={sessions} activeSession={sessionId}
        onSelect={(id) => { setSessionId(id); setView("chat"); }}
        onNew={() => { setSessionId(null); setView("chat"); }}
        onDelete={async (id) => { await api.deleteSession(id); if (id === sessionId) setSessionId(null); refreshSessions(); }}
        theme={theme} onTheme={() => setTheme(theme === "dark" ? "light" : "dark")} health={health}
        collapsed={collapsed} onCollapse={toggleSidebar}
      />
      <main className="flex-1 min-w-0 flex flex-col">
        <PageBoundary resetKey={`${view}/${sub.join("/")}`}>
        {view === "chat" && (
          <ChatView key={sessionId ?? "new"} sessionId={sessionId} models={models}
                    onSession={(id) => { setSessionId(id); refreshSessions(); }} />
        )}
        {view === "playground" && <Playground models={models} route={sub}
                                              onRoute={(p) => { setSub(p); window.history.replaceState(null, "", `#${["playground", ...p].join("/")}`); }}
                                              onOpenRegistry={(name, version) => go("registry", name ? [encodeURIComponent(name), ...(version ? [version] : [])] : [])} />}
        {view === "registry" && <PromptRegistry route={sub} onRoute={(p) => go("registry", p)} onOpenRun={(id) => go("evals", [id])}
                                                onTest={(name, version) => go("playground", [encodeURIComponent(name), version])} />}
        {view === "evals" && <Evals route={sub} onRoute={(p) => go("evals", p)}
                                    onReview={(name, version, run) => go("registry", [encodeURIComponent(name), version, run])} />}
        {view === "usecases" && <UseCasesPage onOpenPrompt={(name) => go("registry", name ? [encodeURIComponent(name)] : [])}
                                              onOpenDataset={(spec) => go("datasets", [encodeURIComponent(spec)])} onOpenRun={(id) => go("evals", [id])}
                                              onOpenStudio={() => go("studio")} />}
        {view === "datasets" && <DatasetsPage spec={sub[0]} onRoute={(p) => go("datasets", p)} />}
        {view === "home" && <Home go={go} health={health} />}
        {view === "doctor" && <DoctorPage />}
        {view === "agents" && <AgentsPage go={go} />}
        {view === "models" && <ModelsPage route={sub} onRoute={(p) => go("models", p)} go={go} />}
        {view === "gateway" && <GatewayPage health={health} />}
        {view === "review" && <ReviewQueue onOpen={(name, version, run) => go("registry", [encodeURIComponent(name), version, ...(run ? [run] : [])])} />}
        {view === "observability" && <Dashboard route={sub} onRoute={(p) => go("observability", p)} />}
        {view === "cli" && <CliGuide />}
        {ROADMAP_VIEWS.includes(view as RoadmapView) && <ComingSoon view={view as RoadmapView} onView={setView} />}
        </PageBoundary>
      </main>
    </div>
    </JobsProvider>
  );
}

function SidebarWithJobs(props: Omit<React.ComponentProps<typeof Sidebar>, "runningEvals">) {
  const { active } = useJobs();
  return <Sidebar {...props} runningEvals={active.length} />;
}
