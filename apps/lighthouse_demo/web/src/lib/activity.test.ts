// Q5/Q6: the Activity UI's state. Run with `npm test` (Node's own test runner; no browser, fake timers and streams).
import { test } from "node:test";
import assert from "node:assert/strict";
import type { QueueJob } from "../api";
import { evalView, finishSentence, fromQueue, isOpen, JobBook, localMidnight, notifies } from "./activity.ts";
import { createJobFeed, STREAM_RETRY_MS, type StreamLike } from "./jobFeed.ts";
import { ACTIVE_POLL_MS, WATCH_POLL_MS, type Clock, type Visibility } from "./poller.ts";

// ------------------------------------------------------------------ fakes
class FakeClock implements Clock {
  time = 0;
  private next = 1;
  private timers = new Map<number, { at: number; fn: () => void }>();
  setTimeout = (fn: () => void, ms: number) => {
    const id = this.next++;
    this.timers.set(id, { at: this.time + ms, fn });
    return id;
  };
  clearTimeout = (handle: unknown) => {
    this.timers.delete(handle as number);
  };
  async advance(ms: number) {
    const until = this.time + ms;
    await settle();
    for (;;) {
      const due = [...this.timers.entries()].filter(([, t]) => t.at <= until).sort((a, b) => a[1].at - b[1].at)[0];
      if (!due) break;
      this.timers.delete(due[0]);
      this.time = due[1].at;
      due[1].fn();
      await settle();
    }
    this.time = until;
  }
}

class FakeTab implements Visibility {
  isHidden = false;
  private listeners = new Set<() => void>();
  hidden = () => this.isHidden;
  subscribe = (fn: () => void) => {
    this.listeners.add(fn);
    return () => this.listeners.delete(fn);
  };
  set(hidden: boolean) {
    this.isHidden = hidden;
    this.listeners.forEach((fn) => fn());
  }
}

class FakeStream implements StreamLike {
  closed = false;
  onerror: ((event: unknown) => void) | null = null;
  private listeners = new Map<string, ((event: { data?: string }) => void)[]>();
  addEventListener = (type: string, fn: (event: { data?: string }) => void) => {
    this.listeners.set(type, [...(this.listeners.get(type) ?? []), fn]);
  };
  close = () => {
    this.closed = true;
  };
  emit(type: string, data?: unknown) {
    (this.listeners.get(type) ?? []).forEach((fn) => fn({ data: data === undefined ? undefined : JSON.stringify(data) }));
  }
  fail() {
    this.onerror?.({});
  }
}

const settle = () => new Promise<void>((resolve) => setImmediate(resolve));

function queueJob(id: string, status: QueueJob["status"], extra: Partial<QueueJob> = {}): QueueJob {
  return {
    job_id: id,
    kind: "platform.doctor",
    label: "Setup check",
    status,
    org_id: "o",
    principal_id: "p",
    resource_type: null,
    resource_id: null,
    progress: null,
    message: null,
    attempts: 0,
    notice_code: null,
    result_ref: null,
    result: null,
    cancel_requested: false,
    queued_at: "2026-12-22T08:00:00Z",
    started_at: null,
    finished_at: isOpen(status) ? null : "2026-12-22T08:01:00Z",
    updated_at: null,
    ...extra,
  };
}

/** An eval.run job (Q6): its resource is the prompt version; the result comes when it finished. */
function evalRun(id: string, status: QueueJob["status"], result: Record<string, unknown> | null = null): QueueJob {
  return queueJob(id, status, {
    kind: "eval.run",
    label: "Evaluation",
    resource_type: "prompt_version",
    resource_id: "lh.claims.intake@3",
    progress: isOpen(status) ? 0.25 : null,
    message: isOpen(status) ? "scoring cases (3/12)" : null,
    started_at: "2026-12-22T08:00:00Z",
    result,
    result_ref: (result?.run_id as string) ?? null,
  });
}

function feed(opts: { list?: () => QueueJob[]; fail?: () => boolean; active?: () => number; watching?: () => number } = {}) {
  const clock = new FakeClock();
  const tab = new FakeTab();
  const streams: FakeStream[] = [];
  const polls: number[] = [];
  const got: QueueJob[][] = [];
  const modes: string[] = [];
  const notices: unknown[] = [];
  const f = createJobFeed({
    open: () => {
      const s = new FakeStream();
      streams.push(s);
      return s;
    },
    poll: async () => {
      polls.push(clock.time);
      if (opts.fail?.()) throw new Error("unavailable");
      return opts.list?.() ?? [];
    },
    onJobs: (jobs) => got.push(jobs),
    onMode: (m) => modes.push(m),
    onNotice: (n) => notices.push(n),
    state: () => ({ active: opts.active?.() ?? 0, watching: opts.watching?.() ?? 0 }),
    clock,
    visibility: tab,
  });
  return { f, clock, tab, streams, polls, got, modes, notices };
}

// ------------------------------------------------------------------ the book
test("a job seen running and then ended is announced once; one first seen ended is not", () => {
  const book = new JobBook();
  assert.deepEqual(book.apply([fromQueue(queueJob("a", "running")), fromQueue(queueJob("old", "succeeded"))]), []);
  const ended = book.apply([fromQueue(queueJob("a", "succeeded"))]);
  assert.deepEqual(
    ended.map((i) => i.key),
    ["queue:a"],
  );
  assert.deepEqual(book.apply([fromQueue(queueJob("a", "succeeded"))]), [], "not twice");
});

test("a job started here is announced even when it ended before it was ever seen open", () => {
  const book = new JobBook();
  book.expect("queue:quick");
  assert.equal(book.apply([fromQueue(queueJob("quick", "succeeded"))]).length, 1);
});

test("an older state arriving after the end does not reopen the job", () => {
  const book = new JobBook();
  book.apply([fromQueue(queueJob("a", "running"))]);
  book.apply([fromQueue(queueJob("a", "failed"))]);
  book.apply([fromQueue(queueJob("a", "running"))]);
  assert.equal(book.get("queue:a")?.status, "failed");
  assert.equal(book.open().length, 0);
});

test("an evaluation is a queue job: what it works on, its progress, and its verdict once it finished", () => {
  const running = fromQueue(evalRun("e", "running"));
  assert.equal(running.subject, "intake v3");
  assert.equal(running.progress, 0.25);
  const view = evalView(evalRun("e", "running"), Date.parse("2026-12-22T08:00:30Z"));
  assert.equal(view.prompt_name, "lh.claims.intake");
  assert.equal(view.version, "3");
  assert.equal(view.status, "running");
  assert.equal(view.phase, "scoring cases (3/12)");
  assert.equal(view.elapsed_s, 30);
  assert.equal(view.done, false);
  const ready = evalView(
    evalRun("e", "succeeded", { run_id: "r1", verdict: "READY FOR HUMAN REVIEW", model: "small", combined_score: 0.9 }),
  );
  assert.equal(ready.status, "finished");
  assert.equal(ready.run_id, "r1");
  assert.equal(ready.model, "small");
  assert.equal(ready.combined_score, 0.9);
  // BLOCKED is a verdict (evidence for a reviewer): the job succeeded, the evaluation screens say "blocked"
  assert.equal(evalView(evalRun("e", "succeeded", { run_id: "r2", verdict: "BLOCKED" })).status, "blocked");
  const failed = evalView({
    ...evalRun("e", "failed"),
    notice: { code: "eval_no_verdict", title: "The evaluation ended without a verdict" } as QueueJob["notice"],
  });
  assert.equal(failed.status, "failed");
  assert.equal(failed.error, "The evaluation ended without a verdict");
  assert.equal(failed.run_id, null);
});

test("open jobs first, then the newest finished; the tray shows at most five", () => {
  const book = new JobBook();
  const jobs = Array.from({ length: 7 }, (_, n) => fromQueue(queueJob(`f${n}`, "succeeded", { finished_at: `2026-12-22T08:0${n}:00Z` })));
  book.apply([...jobs, fromQueue(queueJob("r", "running"))]);
  assert.equal(book.all()[0].key, "queue:r");
  assert.deepEqual(
    book.recent().map((i) => i.id),
    ["f6", "f5", "f4", "f3", "f2"],
  );
});

test("the finish sentence names the work and how it ended in words", () => {
  assert.equal(finishSentence(fromQueue(queueJob("a", "succeeded"))), "Setup check finished.");
  assert.equal(finishSentence(fromQueue(evalRun("e", "failed"))), "Evaluation: intake v3 did not finish.");
});

test("today starts at the person's local midnight, with the offset", () => {
  const iso = localMidnight(new Date(2026, 11, 22, 15, 30));
  assert.match(iso, /^2026-12-22T00:00:00[+-]\d\d:\d\d$/);
  assert.equal(new Date(iso).getTime(), new Date(2026, 11, 22).getTime());
});

// ------------------------------------------------------------------ the live feed
test("live: one list at start, then the stream's events; no polling while it works", async () => {
  const t = feed({ list: () => [queueJob("a", "running")], active: () => 1 });
  t.f.start();
  await t.clock.advance(0);
  assert.equal(t.polls.length, 1, "the list once at start");
  t.streams[0].emit("ready", { type: "ready" });
  assert.equal(t.f.mode(), "live");
  t.streams[0].emit("job", { type: "job", job: queueJob("a", "succeeded") });
  assert.equal(t.got.at(-1)?.[0].status, "succeeded");
  await t.clock.advance(5 * 60 * 1000);
  assert.equal(t.polls.length, 1, "no polls while the stream is live, even with a job open");
  t.f.stop();
});

test("the server's end of a stream opens the next one at once", async () => {
  const t = feed();
  t.f.start();
  t.streams[0].emit("ready");
  t.streams[0].emit("end");
  assert.equal(t.streams.length, 2);
  assert.ok(t.streams[0].closed);
  t.f.stop();
});

test("without the stream: PF2's polling while a job runs, the stream tried again with backoff", async () => {
  let active = 1;
  const t = feed({ active: () => active });
  t.f.start();
  await t.clock.advance(0);
  t.streams[0].fail();
  assert.equal(t.f.mode(), "polling");
  await t.clock.advance(0);
  const afterError = t.polls.length;
  await t.clock.advance(ACTIVE_POLL_MS);
  assert.equal(t.polls.length, afterError + 1, "every few seconds while a job runs");
  assert.equal(t.streams.length, 1);
  await t.clock.advance(STREAM_RETRY_MS);
  assert.equal(t.streams.length, 2, "the stream is tried again");
  t.streams[1].fail();
  await t.clock.advance(STREAM_RETRY_MS);
  assert.equal(t.streams.length, 2, "the second retry waits twice as long");
  await t.clock.advance(STREAM_RETRY_MS);
  assert.equal(t.streams.length, 3);
  t.streams[2].emit("ready");
  assert.equal(t.f.mode(), "live");
  const live = t.polls.length;
  active = 0;
  await t.clock.advance(60_000);
  assert.equal(t.polls.length, live, "back to live: no more polls");
  t.f.stop();
});

test("without the stream and with nothing open, nobody watching: no polls at all", async () => {
  const t = feed();
  t.f.start();
  await t.clock.advance(0);
  t.streams[0].fail();
  await t.clock.advance(0);
  const n = t.polls.length;
  t.tab.set(true); // and a hidden tab tries nothing either
  await t.clock.advance(10 * 60 * 1000);
  assert.equal(t.polls.length, n);
  assert.equal(t.streams.length, 1, "no stream reopened in a hidden tab");
  t.f.stop();
});

test("the Activity page open: polling every 20 s without the stream", async () => {
  const t = feed({ watching: () => 1 });
  t.f.start();
  await t.clock.advance(0);
  t.streams[0].fail();
  await t.clock.advance(0);
  const n = t.polls.length;
  t.tab.set(true);
  t.tab.set(false); // shown again: one poll at once
  await t.clock.advance(0);
  assert.equal(t.polls.length, n + 1);
  await t.clock.advance(WATCH_POLL_MS);
  assert.ok(t.polls.length >= n + 2);
  t.f.stop();
});

test("a hidden tab holds no stream; shown again it catches up and reopens", async () => {
  const t = feed();
  t.f.start();
  await t.clock.advance(0);
  t.streams[0].emit("ready");
  t.tab.set(true);
  assert.ok(t.streams[0].closed);
  const n = t.polls.length;
  t.tab.set(false);
  await t.clock.advance(0);
  assert.equal(t.polls.length, n + 1);
  assert.equal(t.streams.length, 2);
  t.f.stop();
});

test("access lost mid-stream stops everything and passes the notice on", async () => {
  const t = feed({ active: () => 1 });
  t.f.start();
  t.streams[0].emit("ready");
  t.streams[0].emit("access_changed", { type: "access_changed", notice: "job_feed_access_changed" });
  assert.deepEqual(t.notices, ["job_feed_access_changed"]);
  assert.equal(t.f.mode(), "stopped");
  const n = t.polls.length;
  await t.clock.advance(60_000);
  assert.equal(t.polls.length, n);
  assert.equal(t.streams.length, 1);
});

test("a frame that is not JSON is skipped", async () => {
  const t = feed();
  t.f.start();
  t.streams[0].emit("ready");
  (t.streams[0] as any).listeners.get("job")[0]({ data: "{not json" });
  assert.equal(t.got.filter((g) => g.length).length, 0);
  t.f.stop();
});

test("a run's follow-up traces job is listed but raises no finish notice of its own", () => {
  assert.equal(notifies(fromQueue(evalRun("e", "succeeded"))), true);
  assert.equal(notifies(fromQueue(queueJob("t", "succeeded", { kind: "eval.traces" }))), false);
  assert.equal(notifies(fromQueue(queueJob("d", "succeeded"))), true);
});

test("an agent's chat reply is listed but raises no finish notice: the conversation shows it (Q11)", () => {
  for (const kind of ["chat.turn", "chat.turn.local.p0a1b2c3d4e5"]) {
    assert.equal(notifies({ queue: { kind } } as any), false);
  }
  assert.equal(notifies({ queue: { kind: "playground.run" } } as any), true);
});
