import { FrameA11y, SkipLink } from "./components/a11y";
import type React from "react";
import { Suspense, useCallback, useEffect, useState } from "react";
import { api } from "./api";
import { useModels } from "./lib/useModels";
import Sidebar, { ALL_ITEMS, featureOn, permits, TopBar, View } from "./components/Sidebar";
import Home from "./components/Home";
import PageBoundary from "./components/PageBoundary";
import { lazyNamed, lazyPage, PageLoading } from "./components/LazyPage";
import ComingSoon, { ROADMAP_VIEWS, RoadmapView } from "./components/ComingSoon";
import { AccessProvider, SignInGate, useAccess } from "./components/Access";
import { EvalFinishedToast, JobsProvider, Nav, useJobs } from "./components/EvalJobs";
import { ActivityPage, ActivityProvider, ActivityTray } from "./components/Activity";
import { ActivityItem, EVAL_RUN, evalView, PLAYGROUND_RUN, RUN_ROUTE } from "./lib/activity";

// PF6: the first load carries the shell and Home; every other page loads its code when first opened.
const AgentWorkspace = lazyPage(() => import("./components/AgentWorkspace"));
const AgentMarketplace = lazyPage(() => import("./components/AgentMarketplace"));
const Playground = lazyPage(() => import("./components/Playground"));
const PromptRegistry = lazyPage(() => import("./components/PromptRegistry"));
const Dashboard = lazyPage(() => import("./components/Dashboard"));
const Evals = lazyPage(() => import("./components/Evals"));
const DatasetsPage = lazyNamed(
  () => import("./components/Evals"),
  (m) => m.DatasetsPage,
);
const UseCasesPage = lazyNamed(
  () => import("./components/Evals"),
  (m) => m.UseCasesPage,
);
const CliGuide = lazyPage(() => import("./components/CliGuide"));
const ReviewQueue = lazyPage(() => import("./components/ReviewQueue"));
const DoctorPage = lazyPage(() => import("./components/DoctorPage"));
const AgentsPage = lazyNamed(
  () => import("./components/PlatformPages"),
  (m) => m.AgentsPage,
);
const GatewayPage = lazyNamed(
  () => import("./components/PlatformPages"),
  (m) => m.GatewayPage,
);
const ModelsPage = lazyNamed(
  () => import("./components/PlatformPages"),
  (m) => m.ModelsPage,
);
const ScorerLibraryPage = lazyNamed(
  () => import("./components/ScorerLibrary"),
  (m) => m.ScorerLibraryPage,
);
const AccessPage = lazyNamed(
  () => import("./components/AccessPages"),
  (m) => m.AccessPage,
);
const OrganizationsPage = lazyNamed(
  () => import("./components/AccessPages"),
  (m) => m.OrganizationsPage,
);
const JobLimitsPage = lazyNamed(
  () => import("./components/JobLimits"),
  (m) => m.JobLimitsPage,
);

function initialTheme(): "light" | "dark" {
  try {
    const saved = localStorage.getItem("lh-theme");
    if (saved === "light" || saved === "dark") return saved;
  } catch {
    /* storage unavailable */
  }
  return window.matchMedia?.("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

// Hash routes: #<view>[/<sub>/<sub>...], e.g. #registry/<prompt>/<version>/<run>, #evals/<run>, #datasets/<name>,
// #agents/<agent>/<conversation> (an agent's chat, opened from the Agent Registry or Home, ADR-026),
// #marketplace/<agent> (the Agent Registry), #agentsold (the earlier Agents page, feature agents_old)
const VIEWS: View[] = [...ALL_ITEMS.map((i) => i.id), "agents"];
// Links from before the grouped left panel (Track A) keep working.
// #chat/<conversation> (before the Agent Registry) opens the default agent, the Claims Copilot.
const DEFAULT_AGENT = "claims_copilot";
const REDIRECTS: [string, string][] = [
  ["#evals/usecases", "#usecases"],
  ["#evals/datasets", "#datasets"],
  ["#dashboard", "#observability"],
  ["#studio", "#usecases/~new"],
  ["#chat", `#agents/${DEFAULT_AGENT}`],
];
function redirectOldHash() {
  const h = window.location.hash;
  if (h === "#agents") {
    window.history.replaceState(null, "", "#marketplace");
    return;
  } // the agent list moved
  for (const [from, to] of REDIRECTS) {
    if (h === from || h.startsWith(from + "/")) {
      window.history.replaceState(null, "", to + h.slice(from.length));
      return;
    }
  }
}
redirectOldHash();
const viewFromHash = (): View => VIEWS.find((v) => window.location.hash.split("/")[0] === `#${v}`) ?? "home"; // no or unknown hash: Home
const subFromHash = (): string[] => window.location.hash.split("/").slice(1).filter(Boolean);

// The sign-in gate comes first, so no page data is requested before someone has signed in.
export default function App() {
  return (
    <AccessProvider>
      <FrameA11y />
      <SignInGate>
        <Shell />
      </SignInGate>
    </AccessProvider>
  );
}

const narrow = window.matchMedia("(max-width: 900px)");

/** Runs `start` once the browser is idle after the shell showed (at most `wait` ms later); cancelled on unmount. */
function afterShell(start: () => void, wait = 2000): () => void {
  const w = window as Window & {
    requestIdleCallback?: (cb: () => void, o?: { timeout: number }) => number;
    cancelIdleCallback?: (id: number) => void;
  };
  if (w.requestIdleCallback && w.cancelIdleCallback) {
    const id = w.requestIdleCallback(start, { timeout: wait });
    return () => w.cancelIdleCallback!(id);
  }
  const id = window.setTimeout(start, Math.min(300, wait)); // no idle callbacks (Safari): shortly after, within `wait`
  return () => window.clearTimeout(id);
}

function Shell() {
  const { can, features } = useAccess();
  const [requestedView, setViewState] = useState<View>(viewFromHash);
  const [sub, setSub] = useState<string[]>(subFromHash);
  const go = (v: View, parts: string[] = []) => {
    setViewState(v);
    setSub(parts);
    window.history.pushState(null, "", `#${[v, ...parts].join("/")}`);
  };
  const setView = (v: View) => {
    go(v);
    if (narrow.matches) setCollapsed(true);
  };
  useEffect(() => {
    const onPop = () => {
      redirectOldHash();
      setViewState(viewFromHash());
      setSub(subFromHash());
    };
    window.addEventListener("popstate", onPop);
    window.addEventListener("hashchange", onPop);
    return () => {
      window.removeEventListener("popstate", onPop);
      window.removeEventListener("hashchange", onPop);
    };
  }, []);
  const [theme, setTheme] = useState<"light" | "dark">(initialTheme);
  // PF4: the feature switches came with the start call (useAccess), so no page loads before they are known. The full
  // status check (model connection, live settings, conversation store) follows once the shell shows, never before.
  const [health, setHealth] = useState<Record<string, any> | null>(null);
  // a page whose feature is switched off (config/features.yaml) is not reachable by link or history either
  // #agents without an agent (old bookmarks, history) is the Agent Registry; #agents/<agent> is the agent's chat
  const requested: View = requestedView === "agents" && !sub[0] ? "marketplace" : requestedView;
  const permitted = permits(can, requested);
  const view: View = featureOn(features, requested) && permitted ? requested : "home";
  const [collapsed, setCollapsed] = useState<boolean>(() => {
    if (narrow.matches) return true;
    try {
      return localStorage.getItem("lh-sidebar") === "collapsed";
    } catch {
      return false;
    }
  });
  const toggleSidebar = useCallback(
    () =>
      setCollapsed((c) => {
        if (!narrow.matches)
          try {
            localStorage.setItem("lh-sidebar", c ? "open" : "collapsed");
          } catch {
            /* ignore */
          }
        return !c;
      }),
    [],
  );
  useEffect(() => {
    // on a narrow screen or a strong zoom the panel lies over the page, closed at first
    const onChange = () => {
      if (narrow.matches) setCollapsed(true);
    };
    narrow.addEventListener("change", onChange);
    return () => narrow.removeEventListener("change", onChange);
  }, []);
  useEffect(() => {
    // "[" toggles the sidebar (not while typing)
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement;
      if (e.key === "[" && !e.metaKey && !e.ctrlKey && !["INPUT", "TEXTAREA", "SELECT"].includes(t.tagName) && !t.isContentEditable)
        toggleSidebar();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [toggleSidebar]);

  useEffect(() => {
    document.documentElement.classList.toggle("dark", theme === "dark");
    try {
      localStorage.setItem("lh-theme", theme);
    } catch {
      /* ignore */
    }
  }, [theme]);

  useEffect(
    () =>
      afterShell(() =>
        api
          .healthDeep()
          .then(setHealth)
          .catch(() => setHealth({ workspace_auth: "unreachable" })),
      ),
    [],
  );
  // the model list is fetched once (useModels shares it) and only by the pages that show it
  const models = useModels((view === "agents" && !!sub[0]) || view === "playground").data ?? [];
  const openAgent = (agent: string, session: string | null, replace = false) => {
    const parts = [agent, ...(session ? [session] : [])];
    if (replace) {
      setSub(parts);
      window.history.replaceState(null, "", `#${["agents", ...parts].join("/")}`);
    } else go("agents", parts);
  };

  const evalNav: Nav = {
    openRun: (id) => go("evals", id ? [id] : []),
    review: (name, version, run) => go("registry", [encodeURIComponent(name), version, run]),
    configurations: (useCase) => go("usecases", [encodeURIComponent(useCase), "configurations"]),
  };
  // A job opens on its Activity page; a finished evaluation (Q6: eval.run) at its run's results, a Playground run
  // (Q7: playground.run) in the Playground with its answers
  const openItem = (item: ActivityItem) =>
    item.queue?.kind === EVAL_RUN && item.queue.result_ref
      ? go("evals", [item.queue.result_ref])
      : item.queue?.kind === PLAYGROUND_RUN && featureOn(features, "playground")
        ? go("playground", [RUN_ROUTE, item.queue.job_id])
        : go("activity", [item.id]);
  const activityOn = featureOn(features, "activity") && permits(can, "activity");

  return (
    <ActivityProvider
      queue={activityOn}
      onOpen={openItem}
      renderToast={(item, close) =>
        item.queue?.kind === EVAL_RUN ? <EvalFinishedToast job={evalView(item.queue)} nav={evalNav} onClose={close} /> : null
      }
    >
      <JobsProvider nav={evalNav}>
        <div className="flex flex-col h-full">
          <SkipLink />
          <TopBar
            collapsed={collapsed}
            onCollapse={toggleSidebar}
            tray={<ActivityTray onOpenActivity={() => go(activityOn ? "activity" : "evals")} onOpenItem={openItem} />}
          />
          <div className="relative flex flex-1 min-h-0">
            <SidebarWithJobs
              view={view}
              onView={setView}
              theme={theme}
              onTheme={() => setTheme(theme === "dark" ? "light" : "dark")}
              health={health}
              collapsed={collapsed}
              onCollapse={toggleSidebar}
            />
            <main id="main" tabIndex={-1} className="flex-1 min-w-0 flex flex-col">
              <PageBoundary resetKey={view === "agents" ? `agents/${sub[0] ?? ""}` : `${view}/${sub.join("/")}`}>
                <Suspense fallback={<PageLoading />}>
                  {view === "agents" && sub[0] && (
                    <AgentWorkspace
                      agentId={sub[0]}
                      sessionId={sub[1] ?? null}
                      models={models}
                      onRoute={(session, replace) => openAgent(sub[0], session, replace)}
                      onBack={() => go(featureOn(features, "marketplace") ? "marketplace" : "home")}
                    />
                  )}
                  {view === "playground" && (
                    <Playground
                      models={models}
                      route={sub}
                      onRoute={(p) => {
                        setSub(p);
                        window.history.replaceState(null, "", `#${["playground", ...p].join("/")}`);
                      }}
                      onOpenRegistry={(name, version) =>
                        go("registry", name ? [encodeURIComponent(name), ...(version ? [version] : [])] : [])
                      }
                      onOpenJob={(id) => go("activity", [id])}
                    />
                  )}
                  {view === "registry" && (
                    <PromptRegistry
                      route={sub}
                      onRoute={(p) => go("registry", p)}
                      onOpenRun={(id) => go("evals", [id])}
                      onTest={(name, version) => go("playground", [encodeURIComponent(name), version])}
                    />
                  )}
                  {view === "evals" && (
                    <Evals
                      route={sub}
                      onRoute={(p) => go("evals", p)}
                      onReview={(name, version, run) => go("registry", [encodeURIComponent(name), version, run])}
                    />
                  )}
                  {view === "usecases" && (
                    <UseCasesPage
                      route={sub}
                      onRoute={(p) => go("usecases", p)}
                      onOpenPrompt={(name) => go("registry", [encodeURIComponent(name)])}
                      onOpenDataset={(spec) => go("datasets", [encodeURIComponent(spec)])}
                      onOpenRun={(id) => go("evals", [id])}
                    />
                  )}
                  {view === "datasets" && <DatasetsPage spec={sub[0]} onRoute={(p) => go("datasets", p)} />}
                  {view === "scorers" && (
                    <ScorerLibraryPage
                      route={sub}
                      onRoute={(p) => go("scorers", p)}
                      onOpenRun={(id) => go("evals", [id])}
                      onOpenUseCase={(...parts) => go("usecases", parts.map(encodeURIComponent))}
                    />
                  )}
                  {view === "home" && <Home go={go} health={health} features={features} />}
                  {view === "doctor" && <DoctorPage onOpenJob={(id) => go("activity", [id])} />}
                  {view === "activity" && <ActivityPage route={sub} onRoute={(p) => go("activity", p)} onOpenItem={openItem} />}
                  {view === "agentsold" && <AgentsPage go={go} />}
                  {view === "marketplace" && (
                    <AgentMarketplace route={sub} go={go} onRoute={(p) => go("marketplace", p)} features={features} />
                  )}
                  {view === "models" && <ModelsPage route={sub} onRoute={(p) => go("models", p)} go={go} />}
                  {view === "gateway" && <GatewayPage route={sub} health={health} go={go} />}
                  {view === "review" && (
                    <ReviewQueue
                      onOpen={(name, version, run) => go("registry", [encodeURIComponent(name), version, ...(run ? [run] : [])])}
                    />
                  )}
                  {view === "observability" && (
                    <Dashboard route={sub} onRoute={(p) => go("observability", p)} lakebase={features?.lakebase !== false} />
                  )}
                  {view === "cli" && <CliGuide />}
                  {view === "access" && <AccessPage />}
                  {view === "organizations" && <OrganizationsPage />}
                  {view === "joblimits" && <JobLimitsPage />}
                  {ROADMAP_VIEWS.includes(view as RoadmapView) && <ComingSoon view={view as RoadmapView} onView={setView} />}
                </Suspense>
              </PageBoundary>
            </main>
          </div>
        </div>
      </JobsProvider>
    </ActivityProvider>
  );
}

function SidebarWithJobs(props: Omit<React.ComponentProps<typeof Sidebar>, "runningEvals">) {
  const { active } = useJobs();
  return <Sidebar {...props} runningEvals={active.length} />;
}
