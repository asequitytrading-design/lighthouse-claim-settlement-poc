// Polling under control (PF2, docs/spec-performance.md): one poller per timer in the UI.
// - the next poll is scheduled only after the previous one has finished: never two at once;
// - nothing runs while the tab is hidden; when it shows again, one poll runs at once and the timer resumes;
// - `delay()` says how long to wait, or null for "do not poll now" (idle);
// - on failure the wait doubles, bounded; the caller hears every failure and shows a notice after a few;
// - `now()` is the manual refresh: during a poll it runs once more right after, never alongside.
// Framework-free so that it is unit tested with Node's own test runner (`npm test`).

/** How often the jobs list is polled: while a job runs (spec: progress within 2-5 s) and on the Evaluations page. */
export const ACTIVE_POLL_MS = 3000;
export const WATCH_POLL_MS = 20000;
/** The job log is read this often while it is open and the job runs. */
export const LOG_POLL_MS = 2500;
/** Upper bound of the backoff after failures. */
export const MAX_BACKOFF_MS = 60000;
/** Failures in a row after which the user sees a notice instead of silence. */
export const NOTICE_AFTER_FAILURES = 3;

/** Wait before the next jobs poll: only while a job runs or someone watches (the Evaluations page); else none. */
export function jobsPollDelay(state: { active: number; watching: number }): number | null {
  if (state.active > 0) return ACTIVE_POLL_MS;
  if (state.watching > 0) return WATCH_POLL_MS;
  return null;
}

/** Wait after `failures` failures in a row: the normal wait doubled each time, at most `max`. */
export function backoffDelay(base: number, failures: number, max = MAX_BACKOFF_MS): number {
  if (failures <= 0) return base;
  return Math.min(max, base * 2 ** failures);
}

export type Clock = {
  setTimeout: (fn: () => void, ms: number) => unknown;
  clearTimeout: (handle: unknown) => void;
};

export type Visibility = {
  hidden: () => boolean;
  /** Calls `fn` when the tab is shown or hidden; returns the unsubscribe. */
  subscribe: (fn: () => void) => () => void;
};

export type PollerOptions = {
  run: () => Promise<unknown>;
  delay: () => number | null;
  onFailure?: (failures: number, error: unknown) => void;
  onSuccess?: () => void;
  clock?: Clock;
  visibility?: Visibility;
  maxBackoffMs?: number;
};

export type Poller = {
  start: () => void;
  stop: () => void;
  /** Poll now (manual refresh); while a poll runs, once more right after it. */
  now: () => void;
  /** The wanted delay may have changed (a job started or finished, a page opened): reschedule. */
  update: () => void;
  /** Consecutive failures so far. */
  failures: () => number;
};

const browserClock: Clock = {
  setTimeout: (fn, ms) => globalThis.setTimeout(fn, ms),
  clearTimeout: (handle) => globalThis.clearTimeout(handle as ReturnType<typeof globalThis.setTimeout>),
};

const browserVisibility: Visibility = {
  hidden: () => typeof document !== "undefined" && document.visibilityState === "hidden",
  subscribe: (fn) => {
    if (typeof document === "undefined") return () => {};
    document.addEventListener("visibilitychange", fn);
    return () => document.removeEventListener("visibilitychange", fn);
  },
};

export function createPoller(options: PollerOptions): Poller {
  const clock = options.clock ?? browserClock;
  const visibility = options.visibility ?? browserVisibility;
  const maxBackoff = options.maxBackoffMs ?? MAX_BACKOFF_MS;
  let timer: unknown = null;
  let inFlight = false;
  let again = false; // a manual refresh arrived during a poll
  let failures = 0;
  let running = false;
  let unsubscribe: () => void = () => {};

  const clear = () => {
    if (timer !== null) clock.clearTimeout(timer);
    timer = null;
  };

  const schedule = () => {
    clear();
    if (!running || inFlight || visibility.hidden()) return;
    const wanted = options.delay();
    if (wanted === null) return;
    timer = clock.setTimeout(
      () => {
        timer = null;
        void tick();
      },
      backoffDelay(wanted, failures, maxBackoff),
    );
  };

  const tick = async () => {
    if (!running) return;
    if (inFlight) {
      again = true;
      return;
    }
    clear();
    inFlight = true;
    try {
      await options.run();
      failures = 0;
      if (running) options.onSuccess?.();
    } catch (error) {
      failures += 1;
      if (running) options.onFailure?.(failures, error);
    } finally {
      inFlight = false;
    }
    if (!running) return;
    if (again) {
      again = false;
      void tick();
    } else schedule();
  };

  const onVisibility = () => {
    if (!running) return;
    if (visibility.hidden()) clear();
    else if (options.delay() !== null) void tick(); // fresh data when the tab shows again
  };

  return {
    start: () => {
      if (running) return;
      running = true;
      unsubscribe = visibility.subscribe(onVisibility);
      schedule();
    },
    stop: () => {
      running = false;
      again = false;
      clear();
      unsubscribe();
    },
    now: () => void tick(),
    update: () => {
      if (!inFlight) schedule();
    },
    failures: () => failures,
  };
}
