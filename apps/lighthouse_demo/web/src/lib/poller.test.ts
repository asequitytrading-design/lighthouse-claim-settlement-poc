// PF2: polling under control. Run with `npm test` (Node's own test runner; no browser, fake timers).
import { test } from "node:test";
import assert from "node:assert/strict";
import {
  ACTIVE_POLL_MS,
  LOG_POLL_MS,
  MAX_BACKOFF_MS,
  NOTICE_AFTER_FAILURES,
  WATCH_POLL_MS,
  backoffDelay,
  createPoller,
  jobsPollDelay,
  type Clock,
  type Visibility,
} from "./poller.ts";

const FIVE_MINUTES = 5 * 60 * 1000;

/** Timers on a virtual clock; `advance` runs what falls due and lets promises settle in between. */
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
  pending() {
    return this.timers.size;
  }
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

const settle = () => new Promise<void>((resolve) => setImmediate(resolve));

/** A request that records when it started and how many ran at once; `ms` > 0 makes it slow (on the fake clock). */
function request(clock: FakeClock, opts: { ms?: number; fail?: () => boolean } = {}) {
  const calls: number[] = [];
  let open = 0;
  let maxOpen = 0;
  const run = () =>
    new Promise<void>((resolve, reject) => {
      calls.push(clock.time);
      open += 1;
      maxOpen = Math.max(maxOpen, open);
      const finish = () => {
        open -= 1;
        if (opts.fail?.()) reject(new Error("offline"));
        else resolve();
      };
      if (opts.ms) clock.setTimeout(finish, opts.ms);
      else finish();
    });
  return { run, calls, maxOpen: () => maxOpen };
}

const gaps = (times: number[]) => times.slice(1).map((t, i) => t - times[i]);

test("policy: no polling while idle, 2-5 s while a job runs, slow while the Evaluations page is open", () => {
  assert.equal(jobsPollDelay({ active: 0, watching: 0 }), null);
  assert.equal(jobsPollDelay({ active: 2, watching: 0 }), ACTIVE_POLL_MS);
  assert.equal(jobsPollDelay({ active: 1, watching: 1 }), ACTIVE_POLL_MS);
  assert.equal(jobsPollDelay({ active: 0, watching: 1 }), WATCH_POLL_MS);
  for (const ms of [ACTIVE_POLL_MS, LOG_POLL_MS]) assert.ok(ms >= 2000 && ms <= 5000, `${ms} ms is outside 2-5 s`);
});

test("idle: five minutes make no calls", async () => {
  const clock = new FakeClock();
  const req = request(clock);
  const poller = createPoller({ run: req.run, delay: () => null, clock, visibility: new FakeTab() });
  poller.start();
  await clock.advance(FIVE_MINUTES);
  assert.equal(req.calls.length, 0);
  assert.equal(clock.pending(), 0);
});

test("active job: a poll every 2-5 s", async () => {
  const clock = new FakeClock();
  const req = request(clock);
  const poller = createPoller({ run: req.run, delay: () => ACTIVE_POLL_MS, clock, visibility: new FakeTab() });
  poller.start();
  await clock.advance(60000);
  assert.equal(req.calls.length, 20);
  assert.ok(gaps([0, ...req.calls]).every((g) => g >= 2000 && g <= 5000));
});

test("the job finishing stops polling", async () => {
  const clock = new FakeClock();
  const req = request(clock);
  let active = 1;
  const poller = createPoller({ run: req.run, delay: () => jobsPollDelay({ active, watching: 0 }), clock, visibility: new FakeTab() });
  poller.start();
  await clock.advance(10000);
  const before = req.calls.length;
  active = 0;
  poller.update();
  await clock.advance(FIVE_MINUTES);
  assert.ok(before > 0);
  assert.equal(req.calls.length, before);
});

test("hidden tab: no calls; showing it again polls at once and resumes", async () => {
  const clock = new FakeClock();
  const tab = new FakeTab();
  const req = request(clock);
  const poller = createPoller({ run: req.run, delay: () => ACTIVE_POLL_MS, clock, visibility: tab });
  poller.start();
  tab.set(true);
  await clock.advance(FIVE_MINUTES);
  assert.equal(req.calls.length, 0);
  tab.set(false);
  await clock.advance(0);
  assert.equal(req.calls.length, 1);
  await clock.advance(ACTIVE_POLL_MS);
  assert.equal(req.calls.length, 2);
});

test("hidden tab: a job learned of while hidden does not start polling until the tab shows", async () => {
  const clock = new FakeClock();
  const tab = new FakeTab();
  const req = request(clock);
  let active = 0;
  const poller = createPoller({ run: req.run, delay: () => jobsPollDelay({ active, watching: 0 }), clock, visibility: tab });
  poller.start();
  tab.set(true);
  active = 1;
  poller.update();
  await clock.advance(FIVE_MINUTES);
  assert.equal(req.calls.length, 0);
  tab.set(false);
  await clock.advance(ACTIVE_POLL_MS);
  assert.equal(req.calls.length, 2);
});

test("hidden tab while idle: showing it does not start polling", async () => {
  const clock = new FakeClock();
  const tab = new FakeTab();
  const req = request(clock);
  const poller = createPoller({ run: req.run, delay: () => null, clock, visibility: tab });
  poller.start();
  tab.set(true);
  tab.set(false);
  await clock.advance(FIVE_MINUTES);
  assert.equal(req.calls.length, 0);
});

test("slow response: never two polls at once; the next waits for the previous one", async () => {
  const clock = new FakeClock();
  const req = request(clock, { ms: 10000 }); // slower than the 3 s interval
  const poller = createPoller({ run: req.run, delay: () => ACTIVE_POLL_MS, clock, visibility: new FakeTab() });
  poller.start();
  await clock.advance(60000);
  assert.equal(req.maxOpen(), 1);
  assert.ok(gaps(req.calls).every((g) => g >= 10000 + ACTIVE_POLL_MS));
});

test("manual refresh during a poll runs once right after it, never alongside", async () => {
  const clock = new FakeClock();
  const req = request(clock, { ms: 1000 });
  const poller = createPoller({ run: req.run, delay: () => null, clock, visibility: new FakeTab() });
  poller.start();
  poller.now();
  poller.now();
  poller.now();
  await clock.advance(5000);
  assert.equal(req.maxOpen(), 1);
  assert.deepEqual(req.calls, [0, 1000]);
});

test("failures: bounded backoff, the caller told each time, success resets", async () => {
  const clock = new FakeClock();
  let failing = true;
  const req = request(clock, { fail: () => failing });
  const seen: number[] = [];
  let ok = 0;
  const poller = createPoller({
    run: req.run,
    delay: () => ACTIVE_POLL_MS,
    onFailure: (n) => seen.push(n),
    onSuccess: () => (ok += 1),
    clock,
    visibility: new FakeTab(),
  });
  poller.start();
  await clock.advance(10 * 60 * 1000);
  const waits = gaps(req.calls);
  // 3 s, then doubled after each failure, never more than the bound
  assert.deepEqual(waits.slice(0, 5), [6000, 12000, 24000, 48000, MAX_BACKOFF_MS]);
  assert.ok(waits.every((g) => g <= MAX_BACKOFF_MS));
  assert.deepEqual(seen.slice(0, 4), [1, 2, 3, 4]);
  assert.ok(seen.length >= NOTICE_AFTER_FAILURES);
  failing = false;
  poller.now();
  await clock.advance(0);
  assert.equal(ok, 1);
  assert.equal(poller.failures(), 0);
  const at = req.calls.length;
  await clock.advance(ACTIVE_POLL_MS);
  assert.equal(req.calls.length, at + 1); // back to the normal interval
});

test("backoff is bounded", () => {
  assert.equal(backoffDelay(3000, 0), 3000);
  assert.equal(backoffDelay(3000, 1), 6000);
  assert.equal(backoffDelay(3000, 30), MAX_BACKOFF_MS);
});

test("stopped: nothing runs, even a manual refresh", async () => {
  const clock = new FakeClock();
  const req = request(clock);
  const poller = createPoller({ run: req.run, delay: () => ACTIVE_POLL_MS, clock, visibility: new FakeTab() });
  poller.start();
  poller.stop();
  poller.now();
  await clock.advance(FIVE_MINUTES);
  assert.equal(req.calls.length, 0);
});
