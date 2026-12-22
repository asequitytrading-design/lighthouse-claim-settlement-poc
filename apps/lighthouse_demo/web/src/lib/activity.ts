// What the Activity UI shows (Q5, docs/spec-async-jobs.md): background jobs from the queue (`/api/jobs`), evaluations
// included since Q6 (kind `eval.run`; `evalView` gives the evaluation screens their own view of one). `JobBook` keeps
// the latest state of each and says which ones finished since it last saw them open (the finish notices).
// Framework-free so it is unit tested with Node's own test runner (`npm test`).

import type { EvalJob, JobStatus, QueueJob } from "../api";

export type Source = "queue";
export const EVAL_RUN = "eval.run";
export const PLAYGROUND_RUN = "playground.run";
/** The Playground's address of one run (#playground/run/<job id>, Q7); here so the shell needs no Playground code (PF6). */
export const RUN_ROUTE = "run";
/** Follow-up work the person did not start by hand (a run's traces): listed in Activity, never a finish notice of its
 *  own; the evaluation's notice already says the run is done. */
export const FOLLOW_UP_KINDS: ReadonlySet<string> = new Set(["eval.traces"]);
/** An agent's chat reply (Q11; `chat.turn`, or `chat.turn.local.<process>`): the conversation shows it, no toast. */
export const isChatTurn = (kind: string): boolean => kind === "chat.turn" || kind.startsWith("chat.turn.local.");
export const notifies = (item: ActivityItem): boolean => {
  const kind = item.queue?.kind ?? "";
  return !FOLLOW_UP_KINDS.has(kind) && !isChatTurn(kind);
};

export type ActivityItem = {
  /** `queue:<id>`. */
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
};

export const isOpen = (status: JobStatus) => status === "queued" || status === "running";

const ms = (iso: string | null | undefined) => {
  const t = iso ? Date.parse(iso) : NaN;
  return Number.isNaN(t) ? null : t;
};
const short = (name: string) => name.split(".").pop() ?? name;

/** What a job works on, for people: an evaluation's prompt version ("intake v3"), else the resource's short name. */
function subjectOf(job: QueueJob): string | null {
  if (!job.resource_id) return null;
  if (job.resource_type === "prompt_version") {
    const [name, version] = job.resource_id.split("@");
    return `${short(name)} v${version}`;
  }
  return short(job.resource_id);
}

export function fromQueue(job: QueueJob): ActivityItem {
  return {
    key: `queue:${job.job_id}`,
    id: job.job_id,
    source: "queue",
    label: job.label || job.kind,
    subject: subjectOf(job),
    status: job.status,
    progress: job.progress,
    message: job.message,
    queuedAt: ms(job.queued_at),
    finishedAt: ms(job.finished_at),
    queue: job,
  };
}

/** An `eval.run` job as the evaluation screens show it (Q6). Its prompt and version come from the job's resource
 *  (`<prompt>@<version>`); model, dataset and scores from its result once it finished. A run whose verdict is
 *  BLOCKED succeeded as a job (the verdict is evidence for a reviewer) and shows as "blocked". */
export function evalView(job: QueueJob, now = Date.now()): EvalJob {
  const [prompt_name, version] = (job.resource_id ?? "@").split("@");
  const r = (job.result ?? {}) as Record<string, any>;
  const done = !isOpen(job.status);
  const status: EvalJob["status"] =
    job.status === "succeeded" ? (r.verdict === "BLOCKED" ? "blocked" : "finished") : (job.status as EvalJob["status"]);
  const queued = ms(job.queued_at);
  const started = ms(job.started_at);
  const ended = ms(job.finished_at);
  return {
    job_id: job.job_id,
    prompt_name,
    version,
    model: r.model ?? null,
    judges: r.judges ?? true,
    limit: r.limit ?? null,
    dataset: r.dataset ?? null,
    config_id: r.config_id ?? null,
    config_name: r.config_name ?? null,
    status,
    phase: job.message ?? (job.status === "queued" ? "waiting for its turn" : ""),
    done,
    progress: job.progress,
    elapsed_s: started != null ? Math.max(0, ((ended ?? now) - started) / 1000) : null,
    created_at: queued != null ? queued / 1000 : 0,
    run_id: job.result_ref ?? r.run_id ?? null,
    verdict: r.verdict ?? null,
    combined_score: r.combined_score ?? null,
    hard_gate_pass_rate: r.hard_gate_pass_rate ?? null,
    cases: r.cases ?? null,
    error: job.notice?.title ?? null,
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

  /** Apply new states (a page of the list or stream events: never the whole list). Returns the items that ended
   *  now, after being seen open. */
  apply(updates: ActivityItem[]): ActivityItem[] {
    const finished: ActivityItem[] = [];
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
