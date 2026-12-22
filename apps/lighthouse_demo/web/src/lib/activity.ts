// What the Activity UI shows (Q5, docs/spec-async-jobs.md): background jobs from the queue (`/api/jobs`) and, until
// evaluations move onto the queue (Q6), the evaluation jobs (`/api/evals/jobs`), as one kind of item. `JobBook` keeps
// the latest state of each and says which ones finished since it last saw them open (the finish notices).
// Framework-free so it is unit tested with Node's own test runner (`npm test`).

import type { EvalJob, JobStatus, QueueJob } from "../api";

export type Source = "queue" | "evaluation";

export type ActivityItem = {
  /** Unique across sources: `queue:<id>` or `evaluation:<id>`. */
  key: string;
  id: string;
  source: Source;
  /** What kind of work it is ("Setup check", "Evaluation"). */
  label: string;
  /** What it works on, when known ("intake v3"). */
  subject: string | null;
  status: JobStatus;
  /** 0..1, or null when the job does not report it. */
  progress: number | null;
  message: string | null;
  /** Milliseconds since the epoch. */
  queuedAt: number | null;
  finishedAt: number | null;
  queue?: QueueJob;
  evaluation?: EvalJob;
};

export const isOpen = (status: JobStatus) => status === "queued" || status === "running";

const ms = (iso: string | null | undefined) => {
  const t = iso ? Date.parse(iso) : NaN;
  return Number.isNaN(t) ? null : t;
};
const short = (name: string) => name.split(".").pop() ?? name;

export function fromQueue(job: QueueJob): ActivityItem {
  return {
    key: `queue:${job.job_id}`,
    id: job.job_id,
    source: "queue",
    label: job.label || job.kind,
    subject: job.resource_id ? short(job.resource_id) : null,
    status: job.status,
    progress: job.progress,
    message: job.message,
    queuedAt: ms(job.queued_at),
    finishedAt: ms(job.finished_at),
    queue: job,
  };
}

const EVAL_STATUS: Record<EvalJob["status"], JobStatus> = {
  queued: "queued",
  running: "running",
  finished: "succeeded",
  blocked: "failed", // a hard gate or a setup problem stopped it: it did not produce a result to review
  failed: "failed",
  cancelled: "cancelled",
};

/** An evaluation job of the evaluation runner (until Q6 moves it onto the queue). Its times are seconds. */
export function fromEvaluation(job: EvalJob, now = Date.now()): ActivityItem {
  const status = EVAL_STATUS[job.status] ?? "failed";
  const [done, total] = job.progress ?? [0, 0];
  const queuedAt = job.created_at ? job.created_at * 1000 : null;
  return {
    key: `evaluation:${job.job_id}`,
    id: job.job_id,
    source: "evaluation",
    label: "Evaluation",
    subject: `${short(job.prompt_name)} v${job.version}`,
    status,
    progress: total > 0 ? done / total : null,
    message: job.phase || null,
    queuedAt,
    // the runner gives the elapsed time, not the end; close enough for "finished today" and the order of the tray
    finishedAt: isOpen(status) ? null : queuedAt != null && job.elapsed_s != null ? queuedAt + job.elapsed_s * 1000 : now,
    evaluation: job,
  };
}

/** Newest first: open jobs by when they were queued, then finished ones by when they ended. */
export function byRecency(a: ActivityItem, b: ActivityItem): number {
  const at = (i: ActivityItem) => i.finishedAt ?? i.queuedAt ?? 0;
  if (isOpen(a.status) !== isOpen(b.status)) return isOpen(a.status) ? -1 : 1;
  return at(b) - at(a);
}

/** The latest state of each job, and which ones ended since they were last seen open. */
export class JobBook {
  private items = new Map<string, ActivityItem>();
  private seenOpen = new Set<string>();

  /** A job this page just started: its end is announced even when no open state was ever seen (a quick job). */
  expect(key: string) {
    this.seenOpen.add(key);
  }

  /** Apply new states. `complete` names a source whose whole current list this is: items of that source missing
   *  from it are dropped (the evaluation list is always complete; queue pages and stream events are not). Returns the
   *  items that ended now, after being seen open. */
  apply(updates: ActivityItem[], complete?: Source): ActivityItem[] {
    const finished: ActivityItem[] = [];
    if (complete) {
      const present = new Set(updates.map((u) => u.key));
      for (const key of [...this.items.keys()]) if (key.startsWith(`${complete}:`) && !present.has(key)) this.items.delete(key);
    }
    for (const item of updates) {
      const before = this.items.get(item.key);
      // the stream can deliver an older state after a newer one (a poll and an event crossing): keep the ended one
      if (before && !isOpen(before.status) && isOpen(item.status)) continue;
      this.items.set(item.key, item);
      if (isOpen(item.status)) this.seenOpen.add(item.key);
      else if (this.seenOpen.delete(item.key)) finished.push(item);
    }
    return finished;
  }

  get(key: string): ActivityItem | undefined {
    return this.items.get(key);
  }

  all(): ActivityItem[] {
    return [...this.items.values()].sort(byRecency);
  }

  open(): ActivityItem[] {
    return this.all().filter((i) => isOpen(i.status));
  }

  /** The tray's last finished jobs. */
  recent(n = 5): ActivityItem[] {
    return this.all()
      .filter((i) => !isOpen(i.status))
      .slice(0, n);
  }
}

/** Midnight of `now`'s day in the person's own time zone, as ISO 8601 with its offset ("finished today"). */
export function localMidnight(now = new Date()): string {
  const d = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  const offset = -d.getTimezoneOffset();
  const sign = offset >= 0 ? "+" : "-";
  const pad = (n: number) => String(Math.abs(n)).padStart(2, "0");
  const date = `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
  return `${date}T00:00:00${sign}${pad(Math.trunc(offset / 60))}:${pad(offset % 60)}`;
}

/** The sentence a screen reader hears when a job ends (and the toast's title). */
export function finishSentence(item: ActivityItem): string {
  const what = item.subject ? `${item.label}: ${item.subject}` : item.label;
  const how = { succeeded: "finished", failed: "did not finish", cancelled: "was cancelled", queued: "is waiting", running: "is running" }[
    item.status
  ];
  return `${what} ${how}.`;
}

/** How a status reads in lists (colour is never the only sign: the word is always shown). */
export const STATUS_LABEL: Record<JobStatus, string> = {
  queued: "Waiting",
  running: "Running",
  succeeded: "Finished",
  failed: "Did not finish",
  cancelled: "Cancelled",
};
export const STATUS_TONE: Record<JobStatus, string> = {
  queued: "muted",
  running: "accent",
  succeeded: "ok",
  failed: "bad",
  cancelled: "muted",
};
