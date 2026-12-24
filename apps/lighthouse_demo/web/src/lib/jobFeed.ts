// Live job updates for the Activity UI (Q5, QD-7): the server's stream (`/api/jobs/stream`, Server-Sent Events) while it
// works, and PF2's polling while it does not. The stream's `ready` event means live; a `job` event carries one job's new
// state; `end` (before five minutes are over) is reopened at once; an error falls back to polling the job list (only while a job
// is open or someone watches, never in a hidden tab, with backoff) and tries the stream again after a backoff. A
// hidden tab holds no stream: when it shows again, one poll catches up and the stream reopens. `access_changed` stops
// everything and says so. Framework-free so it is unit tested with Node's own test runner (`npm test`).

import type { Notice, QueueJob } from "../api";
import { backoffDelay, createPoller, jobsPollDelay, type Clock, type Poller, type Visibility } from "./poller.ts";

/** What the feed needs of an EventSource (tests pass a fake). */
export type StreamLike = {
  addEventListener: (type: string, listener: (event: { data?: string }) => void) => void;
  onerror: ((event: unknown) => void) | null;
  close: () => void;
};

export type FeedMode = "connecting" | "live" | "polling" | "stopped";

export type FeedOptions = {
  open: () => StreamLike;
  /** The job list for the fallback and to catch up (newest first; open and recently finished jobs). */
  poll: () => Promise<QueueJob[]>;
  onJobs: (jobs: QueueJob[]) => void;
  onMode?: (mode: FeedMode) => void;
  /** The stream ended because the person may no longer see jobs (catalogued notice code). */
  onNotice?: (code: string | Notice) => void;
  /** The fallback's failures, as PF2's polling reports them (a notice after a few). */
  onPollFailure?: (failures: number, error: unknown) => void;
  onPollSuccess?: () => void;
  /** Whether a job is open (poll every few seconds) and whether someone watches (the Activity page). */
  state: () => { active: number; watching: number };
  clock?: Clock;
  visibility?: Visibility;
};

/** First retry of the stream after an error; doubles up to the poller's maximum. */
export const STREAM_RETRY_MS = 5000;

export type JobFeed = {
  start: () => void;
  stop: () => void;
  /** Ask for the list now (a page opened, a job was started here). */
  refresh: () => void;
  /** What `state()` depends on changed: the fallback reschedules. */
  update: () => void;
  mode: () => FeedMode;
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

export function createJobFeed(options: FeedOptions): JobFeed {
  const clock = options.clock ?? browserClock;
  const visibility = options.visibility ?? browserVisibility;
  let mode: FeedMode = "stopped";
  let stream: StreamLike | null = null;
  let retry: unknown = null;
  let errors = 0; // stream errors in a row
  let running = false;
  let unsubscribe: () => void = () => {};

  const setMode = (m: FeedMode) => {
    if (m === mode) return;
    mode = m;
    options.onMode?.(m);
  };

  // PF2's poller; it only runs in "polling" mode (the delay is null otherwise)
  const poller: Poller = createPoller({
    run: () => options.poll().then(options.onJobs),
    delay: () => (mode === "polling" ? jobsPollDelay(options.state()) : null),
    onFailure: (n, e) => options.onPollFailure?.(n, e),
    onSuccess: () => options.onPollSuccess?.(),
    clock,
    visibility,
  });

  const clearRetry = () => {
    if (retry !== null) clock.clearTimeout(retry);
    retry = null;
  };

  const closeStream = () => {
    if (!stream) return;
    stream.onerror = null;
    stream.close();
    stream = null;
  };

  const openStream = () => {
    clearRetry();
    closeStream();
    if (!running || visibility.hidden()) return;
    if (mode !== "polling") setMode("connecting");
    const s = options.open();
    stream = s;
    s.addEventListener("ready", () => {
      if (stream !== s) return;
      errors = 0;
      setMode("live");
      poller.update(); // the fallback stops: its delay is null while live
    });
    s.addEventListener("job", (event) => {
      if (stream !== s || !event.data) return;
      try {
        const body = JSON.parse(event.data) as { job?: QueueJob };
        if (body.job) options.onJobs([body.job]);
      } catch {
        /* a frame that is not JSON is skipped; the next poll or event brings the state */
      }
    });
    s.addEventListener("end", () => {
      if (stream === s) openStream(); // the server closes every stream after a while: open the next one at once
    });
    s.addEventListener("access_changed", (event) => {
      if (stream !== s) return;
      let notice: string | Notice = "job_feed_access_changed";
      try {
        notice = (JSON.parse(event.data ?? "{}") as { notice?: string | Notice }).notice ?? notice;
      } catch {
        /* keep the code */
      }
      stop();
      options.onNotice?.(notice);
    });
    s.onerror = () => {
      if (stream !== s) return;
      closeStream();
      errors += 1;
      setMode("polling");
      poller.now(); // catch up at once, then PF2's schedule
      retry = clock.setTimeout(
        () => {
          retry = null;
          openStream();
        },
        backoffDelay(STREAM_RETRY_MS, errors - 1),
      );
    };
  };

  const onVisibility = () => {
    if (!running) return;
    if (visibility.hidden()) {
      clearRetry();
      closeStream(); // no connection held by a hidden tab
    } else {
      // catch up on what ended while hidden (while polling, the poller does that itself when the tab shows)
      if (mode !== "polling") poller.now();
      openStream();
    }
  };

  function stop() {
    running = false;
    clearRetry();
    closeStream();
    poller.stop();
    unsubscribe();
    setMode("stopped");
  }

  return {
    start: () => {
      if (running) return;
      running = true;
      unsubscribe = visibility.subscribe(onVisibility);
      poller.start();
      poller.now(); // the list once at start: what runs and what ended lately
      openStream();
    },
    stop,
    refresh: () => poller.now(),
    update: () => poller.update(),
    mode: () => mode,
  };
}
