// Home (docs/spec-workspace-v2.md, A4; per persona since X-32): the next step first, then the blocks of
// each persona the person's permissions make them: developer, reviewer, admin. Several add up; nobody
// chooses a view (X-33). Built from existing endpoints only; each block loads on its own,
// so one unavailable source shows its notice without hiding the rest (ADR-023). PF4: the page shows at once; which
// cards ask for anything is decided before any call (lib/homeLoads.ts: never for a switched-off feature), and
// leaving Home cancels the calls still running (lib/abortScope.ts).
import { ReactNode, Suspense, useEffect, useState } from "react";
import {
  BarChart3,
  ClipboardCheck,
  Clock,
  DollarSign,
  FlaskConical,
  Layers,
  Library,
  Loader2,
  MessageSquare,
  TriangleAlert,
  Users,
} from "lucide-react";
import { access, api, DatasetInfo, fmt, forMe, PromptSummary, PublishedPrompt, QueueEntry, UseCaseList } from "../api";
import { useAccess } from "./Access";
import HomeHero, { Next } from "./HomeHero";
import { DAYS, failing, Heading, ReleaseLoop, Signal } from "./HomePulse";
import { lazyPage, PageLoading } from "./LazyPage";
import PageBoundary from "./PageBoundary";
import { Card } from "./Page";
import { Badge, btn, Empty, ErrorNotice, OpenButton, Stat, Verdict } from "./ui";
import { useJobs } from "./EvalJobs";
import type { View } from "./Sidebar";
import { LATER, loadQueue, MAIN } from "../lib/loadQueue";
import { agentSource, featureSwitch, homeLoads, type Persona } from "../lib/homeLoads";
import { useModels } from "../lib/useModels";
import { useReviewQueue } from "../lib/reviewQueue";

type Go = (view: View, parts?: string[]) => void;
// PF6: the administrators' charts (and the chart library) load only when an administrator's Home shows them
const AdminCharts = lazyPage(() => import("./HomeCharts"));
type Load<T> = { data: T | null; error: unknown; loading: boolean };
const queued = loadQueue(4); // Home's own calls (X-109)

/** ``when`` false: nothing is asked for and nothing is shown as missing. Leaving Home (or ``when`` turning false)
 *  aborts the card's calls still running and drops their result (PF4). */
function useLoad<T>(fetcher: () => Promise<T>, when = true, priority = LATER): Load<T> {
  const [state, setState] = useState<Load<T>>({ data: null, error: null, loading: when });
  useEffect(() => {
    if (!when) {
      setState({ data: null, error: null, loading: false });
      return;
    }
    return queued(fetcher, ({ data, error }) => setState({ data, error, loading: false }), priority);
  }, [when]);
  return state;
}

const ver = (v: string) => (/^\d+$/.test(v) ? `v${v}` : v);
const midnight = (ms: number) => new Date(ms).setHours(0, 0, 0, 0);
const daysSince = (ms: number | null) => (ms == null ? 0 : Math.max(0, Math.round((midnight(Date.now()) - midnight(ms)) / 86_400_000))); // calendar days
const ago = (days: number) => (days === 0 ? "today" : `${days} day${days === 1 ? "" : "s"} ago`);
const count = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;
const LONG = 7; // days after which a version waits too long
const LOW = 0.8; // a scorer below this pass rate in its latest run is worth a look
const ROW = "w-full text-left px-4 py-2 hover:bg-sunken flex max-sm:flex-wrap items-center gap-2";

function Section({ title, action, children }: { title: string; action?: ReactNode; children: ReactNode }) {
  return (
    <Card className="overflow-hidden">
      <div className="px-4 pt-3 pb-2 flex items-center gap-2">
        <h2 className="font-medium">{title}</h2>
        <div className="ml-auto text-sm">{action}</div>
      </div>
      {children}
    </Card>
  );
}
const Rows = ({ children }: { children: ReactNode }) => <ul className="divide-y divide-line border-t border-line text-sm">{children}</ul>;

// ------------------------------------------------------------ unfinished use cases
const STEPS = ["Describe", "Records", "Prompt", "Test", "Publish"];
type Progress = { name: string; label: string; prompt: string; version: string | null; run: string | null; done: number; own: boolean };

/** Where each use case stands: how many of STEPS are done. Published ones are finished and left out. */
function unfinished(
  list: UseCaseList,
  prompts: PromptSummary[],
  datasets: DatasetInfo[],
  runs: any[],
  own: (prompt: string) => boolean,
): Progress[] {
  const step = (records: boolean, versions: number, verdict?: string | null) =>
    !records ? 1 : !versions ? 2 : verdict?.startsWith("READY") ? 4 : 3;
  const configured = list.use_cases
    .filter((u) => !u.error && !u.prompt_hidden && !u.prompt.published_version)
    .map((u) => ({
      name: u.name,
      label: u.name,
      prompt: u.prompt_name,
      version: u.latest_version ?? null,
      run: u.latest_run?.run_id ?? null,
      done: step(u.dataset.cases > 0, u.prompt.versions, u.latest_run?.verdict),
      own: own(u.prompt_name),
    }));
  const made = list.managed.flatMap((m) => {
    const name = m.use_case_id;
    const prompt = prompts.find((p) => p.name === name || p.short_name === name);
    if (!name || m.prompt_hidden || list.use_cases.some((u) => u.name === name) || prompt?.published_version) return [];
    const run = runs.find((r) => r.use_case_id === name); // newest first
    return [
      {
        name,
        label: m.label ?? name,
        prompt: prompt?.name ?? name,
        version: prompt?.latest_version ?? null,
        run: run?.run_id ?? null,
        done: step(
          datasets.some((d) => d.use_case === name),
          prompt?.versions ?? 0,
          run?.verdict,
        ),
        own: own(prompt?.name ?? name),
      },
    ];
  });
  return [...made, ...configured].sort((a, b) => Number(b.own) - Number(a.own) || b.done - a.done);
}

const nextStep = (u: Progress) => (u.done === 3 && u.run ? "improve it and test again" : STEPS[u.done].toLowerCase());
const Steps = ({ done }: { done: number }) => (
  <span className="flex gap-0.5" aria-hidden>
    {STEPS.map((s, i) => (
      <span key={s} className={`h-1.5 w-5 rounded ${i < done ? "bg-accent" : "bg-control/30"}`} />
    ))}
  </span>
);

export default function Home({ go, health, features }: { go: Go; health: Record<string, any> | null; features?: Record<string, boolean> }) {
  const on = featureSwitch(features); // switched off in config/features.yaml
  const { me, can, canOwn } = useAccess();
  const { active, openDialog } = useJobs();

  // What a person may do makes the persona, never the name of a role.
  const personas: Persona[] = [
    ...(canOwn("prompt.edit") ? ["developer" as const] : []),
    ...(can("prompt.version.approve") || can("prompt.version.publish") ? ["reviewer" as const] : []),
    ...(can("org.member.manage") || can("org.manage") ? ["admin" as const] : []),
  ];
  const reads = personas.length === 0; // viewers and auditors: the state of things, nothing to do
  const is = (p: Persona) => personas.includes(p);

  const org = me?.active_org?.org_id;
  const load = homeLoads({ on, personas, can, org }); // what each card may ask for, before anything is asked
  const queue = useReviewQueue("home", org, load.queue); // one load with the left panel's count (X-66)
  const runs = useLoad(() => api.evalRunsPage(100, 0, {}), load.runs, MAIN);
  const published = useLoad<PublishedPrompt[]>(() => api.publishedPrompts(), load.published, MAIN);
  const usage = useLoad<any>(() => api.usage(24), load.usage);
  const library = useLoad(() => api.scorerLibrary(), load.library);
  const week = useLoad<any>(() => api.dashboard("overview", { days: DAYS }, {}), load.week, MAIN);
  const orgs = useLoad(() => access.orgs(100, 0), load.orgs);
  // each call takes its own place in the queue; the card reads them as one
  const workCases = useLoad(() => api.useCaseList(), load.work, MAIN);
  const workPrompts = useLoad(() => api.prompts(), load.work, MAIN);
  const workDatasets = useLoad(() => api.datasets(), load.work, MAIN);
  const work: Load<[UseCaseList, PromptSummary[], DatasetInfo[]]> = {
    data: workCases.data && workPrompts.data && workDatasets.data ? [workCases.data, workPrompts.data, workDatasets.data] : null,
    error: workCases.error ?? workPrompts.error ?? workDatasets.error,
    loading: workCases.loading || workPrompts.loading || workDatasets.loading,
  };
  const members = useLoad(() => access.members(org!, 100, 0), load.members);
  // live agents from the Agent Registry (or the earlier list where only that is on); chat needs feature "agents"
  const source = agentSource(on);
  const agents = useLoad(() => (source === "marketplace" ? api.marketplace() : api.agents()) as Promise<{ agents: any[] }>, load.agents);
  // the release loop's model count waits for the main cards (fetched once per page load, shared with the chat)
  const models = useModels(load.models && !runs.loading && !published.loading && !work.loading);

  // review: a version older than the published one has been overtaken and is nobody's next step
  const live = new Map((published.data ?? []).map((p) => [p.name, Number(p.version)]));
  const current = (e: QueueEntry) => !(Number(e.version) < (live.get(e.name) ?? 0));
  const oldestFirst = (a: QueueEntry, b: QueueEntry) => (a.created_ms ?? 0) - (b.created_ms ?? 0);
  const waiting = [...(queue.data?.pending ?? []), ...(queue.data?.approved ?? [])].filter(current);
  const mine = forMe(waiting).sort(oldestFirst);
  const ready = mine.filter((e) => e.evidence);
  const untested = mine.filter((e) => !e.evidence);
  const late = waiting.filter((e) => daysSince(e.created_ms) >= LONG).sort(oldestFirst);
  const decided = (queue.data?.decided ?? [])
    .filter((e) => e.review?.decided_at)
    .sort((a, b) => b.review!.decided_at.localeCompare(a.review!.decided_at));

  // who may edit every prompt here owns only what they wrote; everybody else may edit only their own or shared ones
  const own = (prompt: string) =>
    can("prompt.edit")
      ? [...(queue.data?.pending ?? []), ...(queue.data?.approved ?? []), ...(queue.data?.decided ?? [])].some(
          (e) => e.name === prompt && e.yours,
        )
      : !!work.data?.[1].find((p) => p.name === prompt)?.can_edit;
  const open = work.data && runs.data ? unfinished(work.data[0], work.data[1], work.data[2], runs.data.runs, own) : null;
  const low = (library.data?.scorers ?? [])
    .filter((s) => s.pass_rate != null && s.pass_rate < LOW)
    .sort((a, b) => Number(b.own) - Number(a.own) || a.pass_rate! - b.pass_rate!);

  const used = (usage.data?.by_model ?? []) as { model_key: string; calls: number; errors: number; cost_usd: number }[];
  const sum = (k: "calls" | "errors" | "cost_usd") => used.reduce((n, m) => n + (m[k] ?? 0), 0);
  const errors = sum("errors");
  const connected = health?.workspace_auth === "ok";
  const roles = Object.entries(
    (members.data?.members ?? []).reduce<Record<string, number>>((n, m) => ({ ...n, [m.role]: (n[m.role] ?? 0) + 1 }), {}),
  );

  const openVersion = (e: QueueEntry) =>
    go("registry", [
      encodeURIComponent(e.name),
      e.version,
      ...((e.review?.run_id ?? e.evidence?.run_id) ? [(e.review?.run_id ?? e.evidence?.run_id)!] : []),
    ]);
  const carryOn = (u: Progress): { label: string; open: () => void } =>
    u.done === 1
      ? { label: "Add records", open: () => go("datasets") }
      : u.done === 2
        ? { label: "Write the prompt", open: () => go("registry") }
        : u.done === 3 && u.run
          ? { label: "See the result", open: () => go("evals", [u.run!]) }
          : u.done === 3 && can("eval.run")
            ? { label: "Run evaluation", open: () => openDialog({ promptName: u.prompt, version: u.version ?? undefined }) }
            : { label: "Open the prompt", open: () => go("registry", [encodeURIComponent(u.prompt)]) };

  // ---------------------------------------------------------- what an administrator watches
  const broken = failing(week.data?.by_model);
  const unpriced = (week.data?.by_model ?? []).filter((m: any) => m.input_tokens + m.output_tokens > 0 && !m.cost_usd);
  const admins = (members.data?.members ?? []).filter((m) => m.role === "org_admin").length;
  const lakebase =
    on("lakebase") && health?.lakebase && (health.lakebase.connected || health.lakebase.requested !== "sqlite") ? health.lakebase : null;
  const signals: Signal[] = !is("admin")
    ? []
    : (
        [
          health &&
            (connected
              ? {
                  key: "connection",
                  level: "healthy",
                  title: "Model connection",
                  value: "connected",
                  text: "Evaluations and agents can reach their models.",
                }
              : {
                  key: "connection",
                  level: "attention",
                  title: "Model connection",
                  value: "not connected",
                  text: "Evaluations and agents cannot call a model until it is back.",
                  action: "Open setup checks",
                  open: () => go("doctor"),
                }),
          lakebase &&
            (lakebase.connected
              ? {
                  key: "lakebase",
                  level: "healthy",
                  title: "PostgreSQL",
                  value: "connected",
                  text: "Conversations are stored where they should be.",
                }
              : {
                  key: "lakebase",
                  level: "attention",
                  title: "PostgreSQL",
                  value: lakebase.fallback ? "fell back to sqlite" : "not connected",
                  text: "Conversations are not stored where they should be.",
                  action: "Open setup checks",
                  open: () => go("doctor"),
                }),
          queue.data &&
            (late.length
              ? {
                  key: "late",
                  level: "attention",
                  title: `Waiting for more than ${LONG} days`,
                  value: count(late.length, "version"),
                  text: `The oldest, ${late[0].short_name} ${ver(late[0].version)}, came ${ago(daysSince(late[0].created_ms))}. Nobody has decided on them.`,
                  action: "Open the queue",
                  open: () => go("review"),
                }
              : {
                  key: "late",
                  level: "healthy",
                  title: "Review queue",
                  value: "up to date",
                  text: `No version has waited longer than ${LONG} days.`,
                }),
          library.data &&
            low.length > 0 && {
              key: "low",
              level: "watch",
              title: "Prompt scorers below 80%",
              value: String(low.length),
              text: `${low[0].name} in ${low[0].use_case_label} passes least often.`,
              action: "Open Prompt Scorers",
              open: () => go("scorers"),
            },
          unpriced.length > 0 && {
            key: "price",
            level: "watch",
            title: "Models without a price",
            value: String(unpriced.length),
            text: `Calls to ${unpriced[0].model_key} are missing from every cost figure.`,
            action: "Open Observability",
            open: () => go("observability"),
          },
          members.data &&
            admins === 1 && {
              key: "admins",
              level: "watch",
              title: "Organization admins",
              value: "only 1",
              text: "Nobody can manage members while this person is away.",
              action: "Open Access & roles",
              open: () => go("access"),
            },
          week.data &&
            !broken && {
              key: "calls",
              level: "healthy",
              title: "Model calls",
              value: fmt.int(week.data.kpis?.calls),
              text: `No model fails often in the last ${DAYS} days.`,
            },
        ].filter(Boolean) as Signal[]
      ).sort((a, b) => ["attention", "watch", "healthy"].indexOf(a.level) - ["attention", "watch", "healthy"].indexOf(b.level));
  const level = (l: Signal["level"]) => signals.filter((s) => s.level === l).length;

  // ---------------------------------------------------------- the headline: broken, then waiting, then unfinished
  const next: Next[] = [];
  if (is("admin") && health && !connected)
    next.push({
      key: "connection",
      title: "The model connection needs attention",
      detail: "Evaluations and agents cannot call a model until it is back.",
      action: "Open setup checks",
      open: () => go("doctor"),
    });
  if (is("admin") && broken)
    next.push({
      key: "errors",
      title: `${count(broken.errors, "call")} failed on ${broken.model_key}`,
      detail: `Out of ${fmt.int(broken.calls)} calls in the last ${DAYS} days.`,
      action: "Open Observability",
      open: () => go("observability"),
    });
  if (is("reviewer") && ready.length)
    next.push({
      key: "decide",
      title: `${count(ready.length, "version")} ${ready.length === 1 ? "waits" : "wait"} for your decision`,
      detail: `${ready[0].short_name} ${ver(ready[0].version)} has waited longest. Its evidence is ready to read.`,
      action: "Read the evidence",
      open: () => openVersion(ready[0]),
    });
  if (is("developer") && open?.length)
    next.push({
      key: "continue",
      title: `Continue ${open[0].label}`,
      detail: `${open[0].done} of ${STEPS.length} steps are done. Next: ${nextStep(open[0])}.`,
      action: carryOn(open[0]).label,
      open: carryOn(open[0]).open,
    });
  if (is("admin") && late.length)
    next.push({
      key: "late",
      title: `${count(late.length, "version")} waiting for more than ${LONG} days`,
      detail: "Nobody has decided on them yet.",
      action: "Open the queue",
      open: () => go("review"),
    });
  if (is("reviewer") && !ready.length && untested.length)
    next.push({
      key: "untested",
      title: "Nothing is ready for your decision",
      detail: `${count(untested.length, "version")} still ${untested.length === 1 ? "needs" : "need"} an evaluation first.`,
      action: "Open the queue",
      open: () => go("review"),
    });
  if (!next.length)
    next.push(
      reads
        ? {
            key: "read",
            title: "See how your AI is doing",
            detail: "Published prompts, test results and usage in one place.",
            action: "Open Evaluations",
            open: () => go("evals"),
          }
        : is("developer")
          ? {
              key: "create",
              title: "Everything is up to date",
              detail: "Start something new when you are ready.",
              action: "Create use case",
              open: () => go("usecases", ["~new"]),
            }
          : {
              key: "clear",
              title: "Everything is up to date",
              detail: "Nothing needs you right now.",
              action: "Open Evaluations",
              open: () => go("evals"),
            },
    );
  const loading =
    (is("reviewer") && (queue.loading || published.loading)) ||
    (is("developer") && (work.loading || runs.loading)) ||
    (is("admin") && week.loading);

  // ---------------------------------------------------------- score cards: at most four
  const spin = <Loader2 size={18} className="animate-spin text-muted" aria-label="Loading" />;
  const val = (l: Load<any>, v: ReactNode) => (l.error ? "–" : l.loading ? spin : v);
  const note = (l: Load<any>, v: ReactNode) => (l.error ? "unavailable" : l.loading ? "" : v);
  const cards: Record<string, ReactNode> = {
    decide: (
      <Stat
        key="decide"
        icon={ClipboardCheck}
        label="Ready for your decision"
        onClick={() => go("review")}
        tone={ready.length ? "warn" : undefined}
        value={val(queue, ready.length)}
        note={note(queue, ready.length ? `oldest ${ago(daysSince(ready[0].created_ms))}` : "nothing waiting")}
      />
    ),
    untested: (
      <Stat
        key="untested"
        icon={FlaskConical}
        label="Without an evaluation"
        onClick={() => go("review")}
        value={val(queue, untested.length)}
        note={note(queue, "cannot be approved yet")}
      />
    ),
    decided: (
      <Stat
        key="decided"
        icon={Clock}
        label="Decided in 7 days"
        onClick={() => go("review")}
        value={val(queue, decided.filter((e) => daysSince(Date.parse(e.review!.decided_at)) < 7).length)}
        note={note(queue, "by everyone here")}
      />
    ),
    open: (
      <Stat
        key="open"
        icon={Layers}
        label="Unfinished use cases"
        onClick={() => go("usecases")}
        value={val(work, open?.length ?? "–")}
        note={note(work, open?.length ? `${open.filter((u) => u.own).length} yours` : "all published")}
      />
    ),
    running: (
      <Stat
        key="running"
        icon={FlaskConical}
        label="Evaluations running"
        onClick={() => go("evals")}
        tone={active.length ? "accent" : undefined}
        value={active.length}
        note={
          active.length
            ? active
                .map((j) => `${j.prompt_name.split(".").pop()} ${ver(j.version)}`)
                .slice(0, 2)
                .join(", ")
            : "none running"
        }
      />
    ),
    low: (
      <Stat
        key="low"
        icon={Library}
        label="Prompt scorers below 80%"
        onClick={() => go("scorers")}
        tone={low.length ? "warn" : undefined}
        value={val(library, low.length)}
        note={note(library, "in their latest run")}
      />
    ),
    late: (
      <Stat
        key="late"
        icon={Clock}
        label={`Waiting over ${LONG} days`}
        onClick={() => go("review")}
        tone={late.length ? "warn" : undefined}
        value={val(queue, late.length)}
        note={note(queue, late.length ? `oldest ${ago(daysSince(late[0].created_ms))}` : "nothing waiting")}
      />
    ),
    errors: (
      <Stat
        key="errors"
        icon={TriangleAlert}
        label="Failed calls, last 24 h"
        onClick={() => go("observability")}
        tone={errors ? "bad" : undefined}
        value={val(usage, fmt.int(errors))}
        note={note(usage, `of ${fmt.int(sum("calls"))} calls`)}
      />
    ),
    cost: (
      <Stat
        key="cost"
        icon={DollarSign}
        label="Model cost, last 24 h"
        onClick={() => go("observability")}
        value={val(usage, fmt.usd(sum("cost_usd")))}
        note={note(usage, count(used.length, "model"))}
      />
    ),
    members: (
      <Stat
        key="members"
        icon={Users}
        label="Members"
        onClick={() => go("access")}
        value={val(members, members.data?.total ?? "–")}
        note={note(members, me?.active_org?.name)}
      />
    ),
    published: (
      <Stat
        key="published"
        icon={MessageSquare}
        label="Published prompts"
        onClick={() => go("registry")}
        value={val(published, published.data?.length ?? "–")}
        note={note(published, "in use now")}
      />
    ),
    calls: (
      <Stat
        key="calls"
        icon={BarChart3}
        label="Model calls, last 24 h"
        onClick={() => go("observability")}
        value={val(usage, fmt.int(sum("calls")))}
        note={note(usage, count(errors, "error"))}
      />
    ),
  };
  const order: Record<Persona | "reads", string[]> = {
    admin: ["errors", "late", "cost", "members"],
    reviewer: ["decide", "untested", "decided", "published"],
    developer: ["open", "running", "low", "published"],
    reads: ["published", "running", "calls", "cost"],
  };
  const shownPersonas = (["admin", "reviewer", "developer"] as Persona[]).filter(is);
  // several personas: the first card of each, then the second of each, until there are four
  const needs: Record<string, string> = {
    decide: "review",
    untested: "review",
    decided: "review",
    late: "review",
    open: "usecases",
    running: "evals",
    low: "scorers",
    errors: "observability",
    cost: "observability",
    calls: "observability",
    members: "access",
    published: "playground",
  };
  const lists = (reads ? ["reads" as const] : shownPersonas).map((p) => order[p].filter((k) => on(needs[k])));
  const shown = [...new Set([0, 1, 2, 3].flatMap((i) => lists.map((l) => l[i])).filter(Boolean))].slice(0, 4);

  // ---------------------------------------------------------- blocks
  const versionRow = (e: QueueEntry) => (
    <li key={`${e.name}:${e.version}`}>
      <button onClick={() => openVersion(e)} className={ROW}>
        <span className="font-medium truncate" title={e.name}>
          {e.short_name}
        </span>
        <span className="text-muted">{ver(e.version)}</span>
        <Badge tone={e.status === "approved" ? "accent" : "warn"}>{e.status === "approved" ? "to publish" : "to approve"}</Badge>
        {e.yours && <Badge tone="muted">yours</Badge>}
        <span className="ml-auto flex items-center gap-2 shrink-0">
          {e.evidence ? <Verdict value={e.evidence.verdict} /> : <span className="text-xs text-muted">no evaluation yet</span>}
          <span className="text-xs text-muted w-24 text-right">{ago(daysSince(e.created_ms))}</span>
        </span>
      </button>
    </li>
  );
  const more = (n: number) => n > 5 && <li className="px-4 py-2 text-xs text-muted">and {n - 5} more</li>;

  const blocks: [string, boolean, ReactNode][] = [
    [
      "decide",
      is("reviewer") && on("review"),
      <Section
        title="Waiting for your review"
        action={
          <button onClick={() => go("review")} className={btn.link}>
            Open the queue
          </button>
        }
      >
        <ErrorNotice error={queue.error} compact className="mx-4 mb-3" />
        {queue.data &&
          (mine.length === 0 ? (
            <Empty>Nothing is waiting for your decision.</Empty>
          ) : (
            <Rows>
              {[...ready, ...untested].slice(0, 5).map(versionRow)}
              {more(mine.length)}
            </Rows>
          ))}
      </Section>,
    ],
    [
      "open",
      is("developer") && on("usecases"),
      <Section
        title="Continue building"
        action={
          can("usecase.create") && (
            <button onClick={() => go("usecases", ["~new"])} className={btn.link}>
              Create use case
            </button>
          )
        }
      >
        <ErrorNotice error={work.error ?? runs.error} compact className="mx-4 mb-3" />
        {open &&
          (open.length === 0 ? (
            <Empty>Every use case is published.</Empty>
          ) : (
            <Rows>
              {open.slice(0, 5).map((u) => {
                const step = carryOn(u);
                return (
                  <li key={u.name} className="px-4 py-2 flex max-sm:flex-wrap items-center gap-3">
                    <span className="min-w-0 flex-1">
                      <span className="flex items-center gap-2">
                        <span className="font-medium truncate" title={u.name}>
                          {u.label}
                        </span>
                        {u.own && <Badge tone="muted">yours</Badge>}
                      </span>
                      <span className="flex items-center gap-2 text-xs text-muted mt-1">
                        <Steps done={u.done} />
                        {u.done} of {STEPS.length} · next: {nextStep(u)}
                      </span>
                    </span>
                    <button onClick={step.open} aria-label={`${step.label}: ${u.label}`} className={btn.secondary}>
                      {step.label}
                    </button>
                  </li>
                );
              })}
              {more(open.length)}
            </Rows>
          ))}
      </Section>,
    ],
    [
      "members",
      is("admin") && on("access"),
      <Section
        title="Members and roles"
        action={
          <button onClick={() => go("access")} className={btn.link}>
            Access & roles
          </button>
        }
      >
        <ErrorNotice error={members.error} compact className="mx-4 mb-3" />
        {members.data && (
          <dl className="px-4 pb-3 text-sm grid grid-cols-2 gap-y-2">
            {roles.map(([role, n]) => [
              <dt key={`${role}t`} className="text-muted capitalize">
                {role.replace("_", " ")}
              </dt>,
              <dd key={role}>{n}</dd>,
            ])}
          </dl>
        )}
      </Section>,
    ],
    [
      "late",
      is("admin") && !is("reviewer") && on("review"),
      <Section
        title="Waiting longest for a decision"
        action={
          <button onClick={() => go("review")} className={btn.link}>
            Open the queue
          </button>
        }
      >
        <ErrorNotice error={queue.error} compact className="mx-4 mb-3" />
        {queue.data &&
          (late.length === 0 ? (
            <Empty>Nothing has waited longer than {LONG} days.</Empty>
          ) : (
            <Rows>
              {late.slice(0, 5).map(versionRow)}
              {more(late.length)}
            </Rows>
          ))}
      </Section>,
    ],
    [
      "runs",
      (is("developer") || reads) && on("evals"),
      <Section
        title="Latest evaluations"
        action={
          <button onClick={() => go("evals")} className={btn.link}>
            All runs
          </button>
        }
      >
        <ErrorNotice error={runs.error} compact className="mx-4 mb-3" />
        {runs.data &&
          (runs.data.runs.length === 0 ? (
            <Empty>No evaluation runs yet.</Empty>
          ) : (
            <Rows>
              {runs.data.runs.slice(0, 5).map((r: any) => (
                <li key={r.run_id}>
                  <button onClick={() => go("evals", [r.run_id])} className={ROW}>
                    <span className="font-medium truncate">
                      {String(r.prompt_name ?? "")
                        .split(".")
                        .pop()}
                    </span>
                    <span className="text-muted">{ver(String(r.prompt_version ?? ""))}</span>
                    <span className="ml-auto flex items-center gap-2 shrink-0">
                      <Verdict value={r.verdict} />
                      <span className="text-xs w-12 text-right">{fmt.pct(r.combined_score)}</span>
                      <span className="text-xs text-muted w-24 text-right">{fmt.when(r.finished_at).slice(0, 10)}</span>
                    </span>
                  </button>
                </li>
              ))}
            </Rows>
          ))}
      </Section>,
    ],
    [
      "low",
      is("developer") && on("scorers"),
      <Section
        title="Prompt scorers that often fail"
        action={
          <button onClick={() => go("scorers")} className={btn.link}>
            All prompt scorers
          </button>
        }
      >
        <ErrorNotice error={library.error} compact className="mx-4 mb-3" />
        {library.data &&
          (low.length === 0 ? (
            <Empty>No prompt scorer is below 80% in its latest run.</Empty>
          ) : (
            <Rows>
              {low.slice(0, 5).map((s) => (
                <li key={`${s.use_case}/${s.name}`}>
                  <button onClick={() => go("evals", [s.run_id!])} className={ROW}>
                    <span className="font-medium truncate" title={s.name}>
                      {s.name}
                    </span>
                    <span className="text-muted truncate">{s.use_case_label}</span>
                    <span className="ml-auto shrink-0">
                      <Badge tone="warn">{fmt.pct(s.pass_rate)} passed</Badge>
                    </span>
                  </button>
                </li>
              ))}
              {more(low.length)}
            </Rows>
          ))}
      </Section>,
    ],
    [
      "decided",
      is("reviewer") && on("review"),
      <Section title="Recent decisions">
        {queue.data &&
          (decided.length === 0 ? (
            <Empty>No decisions yet.</Empty>
          ) : (
            <Rows>
              {decided.slice(0, 5).map((e) => (
                <li key={`${e.name}:${e.version}`}>
                  <button onClick={() => openVersion(e)} className={ROW}>
                    <span className="font-medium truncate" title={e.name}>
                      {e.short_name}
                    </span>
                    <span className="text-muted">{ver(e.version)}</span>
                    <span className="ml-auto flex items-center gap-2 shrink-0">
                      <Badge tone={e.status === "rejected" ? "bad" : "ok"}>{e.status}</Badge>
                      <span className="text-xs text-muted w-24 text-right">{ago(daysSince(Date.parse(e.review!.decided_at)))}</span>
                    </span>
                  </button>
                </li>
              ))}
            </Rows>
          ))}
      </Section>,
    ],
    [
      "agents",
      load.agents && (reads || is("developer")),
      <Section
        title="Live agents"
        action={
          <button onClick={() => go(on("agent_marketplace") ? "marketplace" : "agentsold")} className={btn.link}>
            All agents
          </button>
        }
      >
        <div className="px-4 pb-3 text-sm space-y-2">
          <ErrorNotice error={agents.error} compact />
          {agents.data?.agents
            .filter((a) => a.status === "live")
            .slice(0, 4)
            .map((a) => (
              <div key={a.id} className="flex items-start gap-2">
                <MessageSquare size={16} className="text-accent mt-0.5 shrink-0" />
                <div className="min-w-0 flex-1">
                  <div className="font-medium flex items-center gap-1.5">
                    {a.name}
                    {a.is_default && <Badge tone="accent">default</Badge>}
                  </div>
                  <div className="text-xs text-muted truncate" title={a.summary}>
                    {a.summary}
                  </div>
                </div>
                {a.runnable && connected && can("agent.invoke") ? (
                  <OpenButton name={a.name} onClick={() => go("agents", [a.id])} />
                ) : a.opens_in === "use_case" && on("usecases") ? (
                  <OpenButton name={a.name} tip="Open in Use cases" onClick={() => go("usecases")} />
                ) : connected || health == null ? null : (
                  <Badge tone="bad">not connected</Badge>
                )}
              </div>
            ))}
        </div>
      </Section>,
    ],
  ];

  return (
    <div className="flex-1 overflow-y-auto scrollbar-thin bg-sunken dark:bg-bg">
      <div className="max-w-[1680px] mx-auto px-3 sm:px-6 lg:px-8 py-6">
        <HomeHero
          counts={
            is("admin") ? { attention: level("attention") + (broken ? 1 : 0), watch: level("watch"), healthy: level("healthy") } : null
          }
          name={me?.principal?.display_name}
          org={me?.active_org?.name}
          loading={loading}
          next={next}
        />
        <div className="grid grid-cols-2 xl:grid-cols-4 gap-3 mt-4">{shown.map((k) => cards[k])}</div>
        {is("admin") && (
          <>
            <Heading eyebrow="Platform pulse" title="What changed, and why it matters" />
            <ErrorNotice error={week.error} compact className="mb-4" />
            {!week.loading && (
              <PageBoundary resetKey="admin-charts">
                <Suspense fallback={<PageLoading label="Loading charts" />}>
                  <AdminCharts data={week.data} runs={runs.data?.runs ?? []} orgs={orgs.data?.orgs ?? null} signals={signals} go={go} />
                </Suspense>
              </PageBoundary>
            )}
          </>
        )}
        <Heading eyebrow="Your work" title={reads ? "What is going on" : "Pick up where things stand"} />
        <div className="grid xl:grid-cols-2 gap-4 items-start">
          {[0, 1].map((side) => (
            // two columns that each close up, whatever the lists hold
            <div key={side} className="min-w-0 space-y-4">
              {blocks
                .filter(([, show]) => show)
                .filter((_, i) => i % 2 === side)
                .map(([key, , block]) => (
                  <div key={key}>{block}</div>
                ))}
            </div>
          ))}
        </div>
        <Heading eyebrow="Release loop" title="How a change reaches production" />
        <ReleaseLoop
          go={go}
          stages={[
            {
              view: "models",
              title: "Models",
              text: "Choose what may answer",
              count: models.data && count(models.data.length, "model"),
              show: on("models"),
            },
            {
              view: "registry",
              title: "Prompts",
              text: "Every change is a new version",
              count: queue.data && `${count(waiting.length, "version")} in progress`,
              show: on("registry"),
            },
            {
              view: "evals",
              title: "Evaluation",
              text: "Same records, prompt scorers and judges",
              count: runs.data && count(runs.data.total, "run"),
              show: on("evals"),
            },
            {
              view: "review",
              title: "Review",
              text: "A person reads the evidence and decides",
              count: queue.data && `${waiting.filter((e) => e.evidence).length} ready to decide`,
              show: on("review"),
            },
            {
              view: "observability",
              title: "In use",
              text: "Published prompts, watched for quality and cost",
              count: published.data && `${published.data.length} published`,
              show: on("observability"),
            },
          ]}
        />
      </div>
    </div>
  );
}
