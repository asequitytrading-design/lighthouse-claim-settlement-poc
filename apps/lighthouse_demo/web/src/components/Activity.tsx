// Activity (Q5, docs/spec-async-jobs.md): background work in one place. `ActivityProvider` follows the queue's jobs
// (the live stream, PF2's polling when it is unavailable, lib/jobFeed.ts) and, until evaluations move onto the queue
// (Q6), the evaluation runner's jobs (`/api/evals/jobs`, PF2's rules). It announces every job that ends after it was
// seen open, with a toast and a screen-reader message. `useJob` and `RunningInBackground` are what a page uses after
// it started a job; `ActivityTray` sits in the header; `ActivityPage` lists the person's jobs (their organization's
// with `job.view.all`) and `JobPage` shows one.
import { createContext, ReactNode, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { Activity as ActivityIcon, ArrowLeft, CheckCircle2, CircleStop, Clock, Loader2, X, XCircle } from "lucide-react";
import { api, EvalJob, JobCounts, jobs as jobsApi, QueueJob, QueueJobDetail } from "../api";
import {
  ActivityItem,
  finishSentence,
  fromEvaluation,
  fromQueue,
  isOpen,
  JobBook,
  localMidnight,
  STATUS_LABEL,
  STATUS_TONE,
} from "../lib/activity";
import { createJobFeed, FeedMode, JobFeed, StreamLike } from "../lib/jobFeed";
import { jobsPollDelay } from "../lib/poller";
import { usePolling } from "../lib/usePolling";
import { announce } from "./a11y";
import { useAccess } from "./Access";
import { ConfirmDialog } from "./Confirm";
import Page, { Card } from "./Page";
import { Badge, Bar, btn, Empty, ErrorNotice, IconButton, JsonView, KeyValues, OpenButton, Pagination, Stat, usePageState } from "./ui";

type Ctx = {
  /** Every job known here, open first, then the newest finished. */
  items: ActivityItem[];
  open: ActivityItem[];
  recent: ActivityItem[];
  item: (key: string) => ActivityItem | undefined;
  /** The evaluation runner's jobs (the Evaluations page and its dialog read them, until Q6). */
  evalJobs: EvalJob[];
  refreshEvals: () => void;
  /** Keep the evaluation list current while the caller is shown; returns the release. */
  watchEvals: () => () => void;
  /** Keep the queue's list current while the caller is shown (the Activity page); returns the release. */
  watch: () => () => void;
  refresh: () => void;
  /** A job this page just started: follow it and announce its end. */
  started: (job: { job_id: string }, source?: "queue" | "evaluation") => void;
  mode: FeedMode;
  /** The fallback's failures (a notice after a few), or the stream's end when access changed. */
  error: unknown;
  /** Which of the two sources this person and environment have. */
  queueOn: boolean;
  evalsOn: boolean;
  /** Bumped on every change: what reads `items` follows it. */
  version: number;
};

const ActivityContext = createContext<Ctx | null>(null);
export const useActivity = () => useContext(ActivityContext)!;

type Toast = { item: ActivityItem; at: number };

/** `queue` false (feature "activity" off, or no `job.view`): the queue is never asked; `evals` false likewise for the
 *  evaluation runner (feature "evals" off). `renderToast` may give a source its own notice (evaluations keep theirs). */
export function ActivityProvider({
  children,
  queue,
  evals,
  onOpen,
  renderToast,
}: {
  children: ReactNode;
  queue: boolean;
  evals: boolean;
  onOpen: (item: ActivityItem) => void;
  renderToast?: (item: ActivityItem, close: () => void) => ReactNode | null;
}) {
  const book = useRef(new JobBook());
  const [version, setVersion] = useState(0);
  const [toasts, setToasts] = useState<Toast[]>([]);
  const [mode, setMode] = useState<FeedMode>("stopped");
  const [feedError, setFeedError] = useState<unknown>(null);
  const [watching, setWatching] = useState(0);
  const [evalWatching, setEvalWatching] = useState(0);
  const [evalJobs, setEvalJobs] = useState<EvalJob[]>([]);

  const apply = useCallback((updates: ActivityItem[], complete?: "evaluation") => {
    const ended = book.current.apply(updates, complete);
    setVersion((v) => v + 1);
    if (ended.length) {
      setToasts((t) => [...ended.map((item) => ({ item, at: Date.now() })), ...t].slice(0, 3));
      announce(ended.map(finishSentence).join(" "));
    }
  }, []);

  // ---- the queue: live stream, PF2's polling as the fallback
  const stateRef = useRef({ active: 0, watching: 0 });
  stateRef.current = { active: book.current.open().filter((i) => i.source === "queue").length, watching };
  const feed = useRef<JobFeed | null>(null);
  useEffect(() => {
    if (!queue) return;
    const f = createJobFeed({
      open: () => new EventSource("/api/jobs/stream", { withCredentials: true }) as unknown as StreamLike,
      poll: () => jobsApi.list(25, 0).then((page) => page.items),
      onJobs: (list) => apply(list.map(fromQueue)),
      onMode: setMode,
      // the catalogued notice the stream sent (ADR-023); a bare code: the job list answers with its own notice
      onNotice: (notice) => (typeof notice === "object" ? setFeedError(notice) : jobsApi.list(10, 0).then(() => undefined, setFeedError)),
      onPollFailure: (n, e) => n >= 3 && setFeedError(e),
      onPollSuccess: () => setFeedError(null),
      state: () => stateRef.current,
    });
    feed.current = f;
    f.start();
    return () => {
      f.stop();
      feed.current = null;
    };
  }, [queue, apply]);
  useEffect(() => {
    feed.current?.update();
  }, [watching, version]);

  // ---- the evaluation runner (until Q6): PF2's rules, as the evaluation-only provider had them
  const evalActive = evalJobs.filter((j) => !j.done).length;
  const evalsRef = useRef(evals);
  evalsRef.current = evals;
  const loadEvals = useCallback(
    () =>
      !evalsRef.current
        ? Promise.resolve()
        : api.evalJobs().then((list) => {
            setEvalJobs(list);
            apply(
              list.map((j) => fromEvaluation(j)),
              "evaluation",
            );
          }),
    [apply],
  );
  const evalPolling = usePolling(loadEvals, () => (evals ? jobsPollDelay({ active: evalActive, watching: evalWatching }) : null), {
    immediate: true,
  });
  const { now: refreshEvals, update: updateEvals } = evalPolling;
  useEffect(() => {
    updateEvals();
  }, [evalActive, evalWatching, evals, updateEvals]);

  const watchEvals = useCallback(() => {
    setEvalWatching((n) => n + 1);
    refreshEvals();
    return () => setEvalWatching((n) => n - 1);
  }, [refreshEvals]);
  const watch = useCallback(() => {
    setWatching((n) => n + 1);
    feed.current?.refresh();
    return () => setWatching((n) => n - 1);
  }, []);
  const refresh = useCallback(() => {
    feed.current?.refresh();
    refreshEvals();
  }, [refreshEvals]);
  const started = useCallback(
    (job: { job_id: string }, source: "queue" | "evaluation" = "queue") => {
      book.current.expect(`${source}:${job.job_id}`);
      if (source === "queue") feed.current?.refresh();
      else refreshEvals();
    },
    [refreshEvals],
  );

  const value = useMemo<Ctx>(() => {
    const all = book.current.all();
    return {
      items: all,
      open: all.filter((i) => isOpen(i.status)),
      recent: book.current.recent(),
      item: (key) => book.current.get(key),
      evalJobs,
      refreshEvals,
      watchEvals,
      watch,
      refresh,
      started,
      mode,
      error: feedError ?? (evalActive + evalWatching > 0 ? evalPolling.error : null),
      queueOn: queue,
      evalsOn: evals,
      version,
    };
  }, [
    version,
    evalJobs,
    refreshEvals,
    watchEvals,
    watch,
    refresh,
    started,
    mode,
    feedError,
    evalPolling.error,
    evalActive,
    evalWatching,
    queue,
    evals,
  ]);

  const close = (key: string) => setToasts((t) => t.filter((x) => x.item.key !== key));
  return (
    <ActivityContext.Provider value={value}>
      {children}
      <div className="fixed bottom-4 right-4 z-30 space-y-2 w-[22rem]" aria-label="Finished jobs">
        {value.error != null && (value.open.length > 0 || watching + evalWatching > 0) && (
          <ErrorNotice error={value.error} compact onRetry={refresh} className="bg-panel shadow-lg" />
        )}
        {toasts.map(({ item }) => (
          <div key={item.key}>
            {renderToast?.(item, () => close(item.key)) ?? (
              <FinishedToast
                item={item}
                onOpen={() => {
                  onOpen(item);
                  close(item.key);
                }}
                onClose={() => close(item.key)}
              />
            )}
          </div>
        ))}
      </div>
    </ActivityContext.Provider>
  );
}

function StatusIcon({ status, size = 16 }: { status: ActivityItem["status"]; size?: number }) {
  if (isOpen(status)) return <Loader2 size={size} className="animate-spin text-accent shrink-0" aria-hidden />;
  if (status === "succeeded") return <CheckCircle2 size={size} className="text-ok shrink-0" aria-hidden />;
  return <XCircle size={size} className={`${status === "failed" ? "text-bad" : "text-muted"} shrink-0`} aria-hidden />;
}

function FinishedToast({ item, onOpen, onClose }: { item: ActivityItem; onOpen: () => void; onClose: () => void }) {
  useEffect(() => {
    const t = setTimeout(onClose, 30000);
    return () => clearTimeout(t);
  }, []); // eslint-disable-line react-hooks/exhaustive-deps
  const tone = item.status === "succeeded" ? "border-ok/40" : item.status === "failed" ? "border-bad/40" : "border-line";
  return (
    <div role="status" className={`rounded-xl border shadow-lg bg-panel p-3 ${tone}`}>
      <div className="flex items-start gap-2">
        <StatusIcon status={item.status} />
        <div className="flex-1 min-w-0">
          <div className="text-sm font-medium">{finishSentence(item)}</div>
          {item.queue?.notice && <div className="text-xs text-muted">{item.queue.notice.title}</div>}
          <div className="mt-1.5 text-xs">
            <button onClick={onOpen} className={btn.link}>
              {item.status === "succeeded" ? "Open result" : "Open details"}
            </button>
          </div>
        </div>
        <button onClick={onClose} className="text-muted hover:text-ink" aria-label="Close notice" title="Close">
          <X size={14} />
        </button>
      </div>
    </div>
  );
}

// ------------------------------------------------------------------ one job, followed by the page that started it
/** A queue job: its full detail, read again whenever the feed says it changed. `id` null: nothing to follow. */
export function useJob(id: string | null): { job: QueueJobDetail | null; error: unknown; reload: () => void } {
  const activity = useActivity();
  const item = id ? activity.item(`queue:${id}`) : undefined;
  const [job, setJob] = useState<QueueJobDetail | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [tick, setTick] = useState(0);
  // what changes a job's detail: its status, progress and message, as the feed delivers them
  const changed = item ? `${item.status}|${item.progress}|${item.message}|${item.queue?.updated_at}` : "";
  useEffect(() => {
    if (!id) {
      setJob(null);
      return;
    }
    let live = true;
    jobsApi
      .get(id)
      .then((j) => {
        if (!live) return;
        setJob(j);
        setError(null);
      })
      .catch((e) => live && setError(e));
    return () => {
      live = false;
    };
  }, [id, changed, tick]);
  return { job, error, reload: () => setTick((t) => t + 1) };
}

/** Shown by a page after it started a job: what runs, how far it is, and that the person may leave. */
export function RunningInBackground({ job, onOpen }: { job: QueueJobDetail | null; onOpen: () => void }) {
  if (!job || !isOpen(job.status)) return null;
  const waiting = job.status === "queued";
  return (
    <div role="status" className="rounded-xl border border-accent/30 bg-accent/5 px-4 py-3 flex items-start gap-3 text-sm mb-4">
      {waiting ? <Clock size={18} className="text-accent shrink-0 mt-0.5" aria-hidden /> : <StatusIcon status={job.status} size={18} />}
      <div className="min-w-0 flex-1 space-y-1.5">
        <div className="font-medium">
          {waiting ? "Waiting to run in the background" : "Running in the background"}: {job.label}
        </div>
        {!waiting && job.progress != null && <Bar value={job.progress} />}
        <div className="text-muted">
          {waiting && job.ahead > 0 ? `${job.ahead} ${job.ahead === 1 ? "job waits" : "jobs wait"} before it. ` : ""}
          {job.message ? `${job.message}. ` : ""}You can leave this page: a notice appears when it ends.
        </div>
        <button onClick={onOpen} className={btn.link}>
          Open in Activity
        </button>
      </div>
    </div>
  );
}

// ------------------------------------------------------------------ header tray
export function ActivityTray({ onOpenActivity, onOpenItem }: { onOpenActivity: () => void; onOpenItem: (item: ActivityItem) => void }) {
  const { open, recent, queueOn, evalsOn } = useActivity();
  const [shown, setShown] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!shown) return;
    const outside = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) setShown(false);
    };
    const esc = (e: KeyboardEvent) => {
      if (e.key === "Escape") setShown(false);
    };
    document.addEventListener("mousedown", outside);
    document.addEventListener("keydown", esc);
    return () => {
      document.removeEventListener("mousedown", outside);
      document.removeEventListener("keydown", esc);
    };
  }, [shown]);
  if (!queueOn && !evalsOn) return null;
  const pick = (f: () => void) => () => {
    setShown(false);
    f();
  };
  const label = open.length ? `Activity: ${open.length} running` : "Activity";
  return (
    <div ref={ref} className="relative">
      <button
        onClick={() => setShown((s) => !s)}
        aria-expanded={shown}
        aria-haspopup="dialog"
        aria-label={label}
        title={label}
        className={`h-9 px-2.5 inline-flex items-center gap-1.5 rounded-lg text-sm ${shown ? "bg-selected text-accent" : "text-muted hover:bg-sunken hover:text-ink"}`}
      >
        {open.length ? <Loader2 size={16} className="animate-spin text-accent" aria-hidden /> : <ActivityIcon size={16} aria-hidden />}
        {open.length > 0 && <span className="tabular-nums text-xs font-semibold text-accent">{open.length}</span>}
      </button>
      {shown && (
        <div
          role="dialog"
          aria-label="Activity"
          className="absolute right-0 top-full mt-2 w-80 rounded-xl border border-line bg-panel shadow-lg p-2 z-50"
        >
          <TrayList title="Running" items={open} empty="Nothing runs in the background." onPick={(i) => pick(() => onOpenItem(i))()} />
          <TrayList title="Finished lately" items={recent} empty="No job has ended yet." onPick={(i) => pick(() => onOpenItem(i))()} />
          <div className="border-t border-line mt-1 pt-2 px-1">
            <button onClick={pick(onOpenActivity)} className={btn.secondary}>
              <ActivityIcon size={14} /> Open Activity
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

function TrayList({
  title,
  items,
  empty,
  onPick,
}: {
  title: string;
  items: ActivityItem[];
  empty: string;
  onPick: (i: ActivityItem) => void;
}) {
  return (
    <div className="mb-1">
      <div className="px-2 pt-1 pb-1 text-xs font-semibold uppercase tracking-wide text-muted">{title}</div>
      {items.length === 0 ? (
        <div className="px-2 pb-1 text-xs text-muted">{empty}</div>
      ) : (
        <ul>
          {items.map((i) => (
            <li key={i.key}>
              <button
                onClick={() => onPick(i)}
                className="w-full flex items-center gap-2 rounded-lg px-2 py-1.5 text-left text-sm hover:bg-sunken"
              >
                <StatusIcon status={i.status} size={14} />
                <span className="min-w-0 flex-1 truncate">
                  {i.label}
                  {i.subject && <span className="text-muted"> · {i.subject}</span>}
                </span>
                <span className="text-xs text-muted whitespace-nowrap">
                  {isOpen(i.status) && i.progress != null ? `${Math.round(i.progress * 100)}%` : STATUS_LABEL[i.status]}
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

// ------------------------------------------------------------------ the Activity page
const FILTERS: { id: string; label: string; status?: QueueJob["status"][] }[] = [
  { id: "all", label: "All" },
  { id: "running", label: "Running", status: ["running"] },
  { id: "queued", label: "Waiting", status: ["queued"] },
  { id: "failed", label: "Did not finish", status: ["failed"] },
];

const when = (ms: number | null) => (ms == null ? "–" : new Date(ms).toLocaleString(undefined, { dateStyle: "short", timeStyle: "short" }));
const th = "text-left font-medium px-3 py-2 whitespace-nowrap";
const td = "px-3 py-2 align-top";

export function ActivityPage({
  route,
  onRoute,
  onOpenItem,
}: {
  route: string[];
  onRoute: (p: string[]) => void;
  onOpenItem: (item: ActivityItem) => void;
}) {
  if (route[0]) return <JobPage id={route[0]} onBack={() => onRoute([])} />;
  return <ActivityList onOpen={(id) => onRoute([id])} onOpenItem={onOpenItem} />;
}

function ActivityList({ onOpen, onOpenItem }: { onOpen: (id: string) => void; onOpenItem: (item: ActivityItem) => void }) {
  const activity = useActivity();
  const { canOwn } = useAccess();
  const { watch, watchEvals, evalsOn } = activity;
  useEffect(() => watch(), [watch]); // the list stays current while the page is shown (PF2 rules without the stream)
  useEffect(() => (evalsOn ? watchEvals() : undefined), [evalsOn, watchEvals]);
  const [filter, setFilter] = useState("all");
  const paging = usePageState([filter]);
  const [list, setList] = useState<{ items: QueueJob[]; total: number } | null>(null);
  const [counts, setCounts] = useState<JobCounts | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [cancelling, setCancelling] = useState<QueueJob | null>(null);
  const status = FILTERS.find((f) => f.id === filter)?.status;
  // read again on every change the feed reports: the list is the server's (paged, scoped), the feed only says when
  useEffect(() => {
    if (!activity.queueOn) return;
    let live = true;
    Promise.all([jobsApi.list(paging.size, paging.offset, status), jobsApi.summary(localMidnight())])
      .then(([page, summary]) => {
        if (!live) return;
        setList(page);
        setCounts(summary.counts);
        setError(null);
      })
      .catch((e) => live && setError(e));
    return () => {
      live = false;
    };
  }, [activity.queueOn, activity.version, paging.size, paging.offset, filter]); // eslint-disable-line react-hooks/exhaustive-deps

  const evals = activity.items.filter((i) => i.source === "evaluation");
  const today = new Date(localMidnight()).getTime();
  const evalCount = (s: QueueJob["status"][]) =>
    evals.filter((i) => s.includes(i.status) && (isOpen(i.status) || (i.finishedAt ?? 0) >= today)).length;
  const card = (s: QueueJob["status"][]) => (counts ? s.reduce((n, k) => n + counts[k], 0) : 0) + evalCount(s);
  const loading = activity.queueOn && counts == null && error == null;

  return (
    <Page
      title="Activity"
      subtitle="Background work: what runs, waits and how it ended"
      info={
        <>
          Long work runs in the background, so nobody waits for it: you can leave a page and come back. Activity lists the jobs you started
          (and your organization's, when your role may see them). Evaluations are listed here too.
        </>
      }
    >
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-3 mb-6">
        <Stat label="Running" value={loading ? "…" : card(["running"])} tone="accent" onClick={() => setFilter("running")} />
        <Stat label="Waiting" value={loading ? "…" : card(["queued"])} onClick={() => setFilter("queued")} />
        <Stat label="Finished today" value={loading ? "…" : card(["succeeded"])} tone="ok" />
        <Stat
          label="Did not finish today"
          value={loading ? "…" : card(["failed"])}
          tone={card(["failed"]) ? "bad" : undefined}
          onClick={() => setFilter("failed")}
        />
      </div>
      <ErrorNotice error={error ?? activity.error} className="mb-4" onRetry={activity.refresh} />
      {activity.queueOn && (
        <Card className="overflow-hidden mb-6">
          <div className="flex flex-wrap items-center gap-1 px-3 py-2 border-b border-line" role="group" aria-label="Show">
            {FILTERS.map((f) => (
              <button
                key={f.id}
                onClick={() => setFilter(f.id)}
                aria-pressed={filter === f.id}
                className={`rounded-md px-2.5 py-1 text-xs ${filter === f.id ? "bg-selected font-semibold text-accent" : "text-muted hover:bg-sunken"}`}
              >
                {f.label}
              </button>
            ))}
          </div>
          {list && list.items.length === 0 ? (
            <div className="p-4">
              <Empty>{filter === "all" ? "No background job yet. Jobs you start show here." : "No job in this state."}</Empty>
            </div>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead className="bg-sunken/60 text-muted">
                  <tr>
                    <th className={th}>Job</th>
                    <th className={th}>Status</th>
                    <th className={th}>Progress</th>
                    <th className={th}>Started</th>
                    <th className={th}>Ended</th>
                    <th className={th}>Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {(list?.items ?? []).map((j) => {
                    const i = fromQueue(j);
                    const cancellable = isOpen(j.status) && !j.cancel_requested && canOwn("job.cancel");
                    return (
                      <tr key={j.job_id} className="border-t border-line">
                        <td className={td}>
                          <div className="font-medium">{i.label}</div>
                          {i.subject && <div className="text-xs text-muted">{i.subject}</div>}
                        </td>
                        <td className={td}>
                          <Badge tone={STATUS_TONE[j.status]}>
                            {j.cancel_requested && isOpen(j.status) ? "Stopping" : STATUS_LABEL[j.status]}
                          </Badge>
                        </td>
                        <td className={`${td} w-48`}>{isOpen(j.status) ? <Progress item={i} /> : <span className="text-muted">–</span>}</td>
                        <td className={`${td} whitespace-nowrap`}>{when(i.queuedAt)}</td>
                        <td className={`${td} whitespace-nowrap`}>{when(i.finishedAt)}</td>
                        <td className={`${td} whitespace-nowrap`}>
                          <span className="inline-flex gap-1">
                            <OpenButton name={i.label} onClick={() => onOpen(j.job_id)} />
                            {cancellable && (
                              <IconButton
                                icon={CircleStop}
                                label={`Cancel ${i.label}`}
                                tip="Cancel"
                                danger
                                onClick={() => setCancelling(j)}
                              />
                            )}
                          </span>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
          <Pagination total={list?.total ?? 0} page={paging.page} size={paging.size} onPage={paging.setPage} onSize={paging.setSize} />
        </Card>
      )}
      {activity.evalsOn && <EvaluationList items={evals} onOpenItem={onOpenItem} />}
      {cancelling && (
        <ConfirmDialog
          title={`Cancel ${cancelling.label}?`}
          action="Cancel job"
          icon={CircleStop}
          check={() => jobsApi.cancelImpact(cancelling.job_id)}
          onConfirm={() =>
            jobsApi.cancel(cancelling.job_id).then(() => {
              setCancelling(null);
              activity.refresh();
            })
          }
          onClose={() => setCancelling(null)}
        >
          <p>A waiting job is cancelled at once. A running one is asked to stop and ends when it reaches a safe point.</p>
        </ConfirmDialog>
      )}
    </Page>
  );
}

function Progress({ item }: { item: ActivityItem }) {
  if (item.status === "queued") return <span className="text-muted">Waiting</span>;
  return (
    <div className="space-y-1">
      {item.progress != null ? <Bar value={item.progress} /> : <span className="text-muted">Running</span>}
      {item.message && <div className="text-xs text-muted truncate">{item.message}</div>}
    </div>
  );
}

/** Evaluations until they run on the queue (Q6): the runner's own list, kept in this process; opened on Evaluations. */
function EvaluationList({ items, onOpenItem }: { items: ActivityItem[]; onOpenItem: (item: ActivityItem) => void }) {
  const paging = usePageState([]);
  const visible = items.slice(paging.offset, paging.offset + paging.size);
  return (
    <Card className="overflow-hidden">
      <div className="px-3 py-2 border-b border-line text-sm font-medium">Evaluations</div>
      {items.length === 0 ? (
        <div className="p-4">
          <Empty>No evaluation has run since the app started.</Empty>
        </div>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead className="bg-sunken/60 text-muted">
              <tr>
                <th className={th}>Evaluation</th>
                <th className={th}>Status</th>
                <th className={th}>Progress</th>
                <th className={th}>Started</th>
                <th className={th}>Actions</th>
              </tr>
            </thead>
            <tbody>
              {visible.map((i) => (
                <tr key={i.key} className="border-t border-line">
                  <td className={td}>{i.subject}</td>
                  <td className={td}>
                    <Badge tone={STATUS_TONE[i.status]}>{STATUS_LABEL[i.status]}</Badge>
                  </td>
                  <td className={`${td} w-48`}>{isOpen(i.status) ? <Progress item={i} /> : <span className="text-muted">–</span>}</td>
                  <td className={`${td} whitespace-nowrap`}>{when(i.queuedAt)}</td>
                  <td className={td}>
                    <OpenButton name={`evaluation ${i.subject}`} onClick={() => onOpenItem(i)} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <Pagination total={items.length} page={paging.page} size={paging.size} onPage={paging.setPage} onSize={paging.setSize} />
    </Card>
  );
}

// ------------------------------------------------------------------ one job
function JobPage({ id, onBack }: { id: string; onBack: () => void }) {
  const { job, error, reload } = useJob(id);
  const activity = useActivity();
  const { canOwn } = useAccess();
  const [cancelling, setCancelling] = useState(false);
  const item = job ? fromQueue(job) : null;
  return (
    <Page
      title={job?.label ?? "Job"}
      subtitle={job ? STATUS_LABEL[job.status] : undefined}
      actions={
        <span className="inline-flex gap-2">
          <button onClick={onBack} className={btn.back}>
            <ArrowLeft size={15} /> Activity
          </button>
          {job && isOpen(job.status) && !job.cancel_requested && canOwn("job.cancel") && (
            <IconButton icon={CircleStop} label={`Cancel ${job.label}`} tip="Cancel" danger onClick={() => setCancelling(true)} />
          )}
        </span>
      }
    >
      <ErrorNotice error={error} className="mb-4" onRetry={reload} />
      {!job && !error && <Card className="p-4 text-sm text-muted">Loading…</Card>}
      {job && item && (
        <div className="space-y-4">
          {job.notice && <ErrorNotice error={job.notice} />}
          <Card className="p-4 space-y-3">
            {isOpen(job.status) && <Progress item={item} />}
            <KeyValues
              rows={[
                [
                  "Status",
                  <Badge tone={STATUS_TONE[job.status]}>
                    {job.cancel_requested && isOpen(job.status) ? "Stopping" : STATUS_LABEL[job.status]}
                  </Badge>,
                ],
                ...(job.status === "queued" ? ([["Waiting before it", String(job.ahead)]] as [string, ReactNode][]) : []),
                ["Queued", when(item.queuedAt)],
                ["Started", job.started_at ? when(Date.parse(job.started_at)) : "–"],
                ["Ended", when(item.finishedAt)],
                ...(job.attempts > 1 ? ([["Attempts", String(job.attempts)]] as [string, ReactNode][]) : []),
              ]}
            />
          </Card>
          {job.result != null && (
            <Card className="p-4">
              <div className="text-sm font-medium mb-2">Result</div>
              <JsonView value={job.result} />
            </Card>
          )}
          <Card className="overflow-hidden">
            <div className="px-3 py-2 border-b border-line text-sm font-medium">Events</div>
            {job.events.length === 0 ? (
              <div className="p-4">
                <Empty>No event yet.</Empty>
              </div>
            ) : (
              <ol className="divide-y divide-line text-sm">
                {job.events.map((e) => (
                  <li key={e.seq} className="px-3 py-2 flex flex-wrap gap-x-4">
                    <span className="text-muted whitespace-nowrap">{e.at ? new Date(e.at).toLocaleTimeString() : "–"}</span>
                    <span className="font-medium">{EVENT_LABEL[e.kind] ?? e.kind}</span>
                    {e.progress != null && <span className="text-muted">{Math.round(e.progress * 100)}%</span>}
                    {e.message && <span className="text-muted">{e.message}</span>}
                  </li>
                ))}
              </ol>
            )}
          </Card>
        </div>
      )}
      {cancelling && job && (
        <ConfirmDialog
          title={`Cancel ${job.label}?`}
          action="Cancel job"
          icon={CircleStop}
          check={() => jobsApi.cancelImpact(job.job_id)}
          onConfirm={() =>
            jobsApi.cancel(job.job_id).then(() => {
              setCancelling(false);
              activity.refresh();
              reload();
            })
          }
          onClose={() => setCancelling(false)}
        >
          <p>A waiting job is cancelled at once. A running one is asked to stop and ends when it reaches a safe point.</p>
        </ConfirmDialog>
      )}
    </Page>
  );
}

const EVENT_LABEL: Record<string, string> = {
  queued: "Queued",
  started: "Started",
  progress: "Progress",
  succeeded: "Finished",
  failed: "Did not finish",
  cancel_requested: "Cancel asked",
  cancelled: "Cancelled",
};
