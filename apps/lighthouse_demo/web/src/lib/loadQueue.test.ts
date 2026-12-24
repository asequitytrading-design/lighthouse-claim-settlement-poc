import assert from "node:assert/strict";
import { test } from "node:test";

import { scopedSignal } from "./abortScope.ts";
import { LATER, MAIN, loadQueue } from "./loadQueue.ts";

const turn = () => new Promise((resolve) => setTimeout(resolve, 0));

/** Loads that answer only when the test says so. */
function loads() {
  const started: string[] = [];
  const finish = new Map<string, () => void>();
  const signals = new Map<string, AbortSignal | undefined>();
  const fetcher = (name: string) => () => {
    started.push(name);
    signals.set(name, scopedSignal());
    return new Promise<string>((resolve) => finish.set(name, () => resolve(name)));
  };
  return { started, finish, signals, fetcher };
}

test("a few at a time, the main ones first, each with its own abort signal", async () => {
  const queued = loadQueue(2);
  const { started, finish, signals, fetcher } = loads();
  const done: string[] = [];
  for (const [name, priority] of [
    ["usage", LATER],
    ["agents", LATER],
    ["runs", MAIN],
    ["work", MAIN],
  ] as const) {
    queued(fetcher(name), ({ data }) => done.push(data!), priority);
  }
  await turn();
  assert.deepEqual(started, ["runs", "work"]);
  assert.ok(signals.get("runs") instanceof AbortSignal);
  finish.get("runs")!();
  await turn();
  assert.deepEqual(started, ["runs", "work", "usage"]);
  assert.deepEqual(done, ["runs"]);
});

test("a cancelled load gives its slot back, and one cancelled while waiting never starts", async () => {
  const queued = loadQueue(1);
  const { started, signals, fetcher } = loads();
  const first = queued(fetcher("first"), () => assert.fail("cancelled"));
  const second = queued(fetcher("second"), () => assert.fail("cancelled"));
  queued(fetcher("third"), () => {});
  await turn();
  second();
  first();
  await turn();
  assert.deepEqual(started, ["first", "third"]);
  assert.equal(signals.get("first")!.aborted, true);
});
