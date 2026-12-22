// PF4: leaving Home cancels its card calls. Run with `npm test` (Node's own test runner; no browser).
import { test } from "node:test";
import assert from "node:assert/strict";
import { scopedSignal, startLoad, withSignal } from "./abortScope.ts";

/** A stand-in for api.ts `json()`: reads the scope's signal synchronously, as the real one does, and waits. */
function fakeCall(calls: AbortSignal[]): Promise<string> {
  const signal = scopedSignal();
  if (signal) calls.push(signal);
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => resolve("data"), 20);
    signal?.addEventListener("abort", () => {
      clearTimeout(timer);
      reject(Object.assign(new Error("aborted"), { name: "AbortError" }));
    });
  });
}

test("every call a load starts carries its signal", async () => {
  const calls: AbortSignal[] = [];
  const results: unknown[] = [];
  await new Promise<void>((resolve) => {
    startLoad(
      () => Promise.all([fakeCall(calls), fakeCall(calls), fakeCall(calls)]),
      (r) => {
        results.push(r.data);
        resolve();
      },
    );
  });
  assert.equal(calls.length, 3);
  assert.ok(calls.every((s) => s === calls[0]));
  assert.deepEqual(results, [["data", "data", "data"]]);
});

test("leaving cancels the calls and drops the result", async () => {
  const calls: AbortSignal[] = [];
  let delivered = false;
  const cancel = startLoad(
    () => fakeCall(calls),
    () => {
      delivered = true;
    },
  );
  cancel();
  await new Promise((r) => setTimeout(r, 40));
  assert.equal(calls.length, 1);
  assert.equal(calls[0].aborted, true);
  assert.equal(delivered, false, "a cancelled card sets no state");
});

test("a failure reaches the card as its error", async () => {
  const error = new Error("unavailable");
  const result = await new Promise<{ data: unknown; error: unknown }>((resolve) => startLoad(() => Promise.reject(error), resolve));
  assert.deepEqual(result, { data: null, error });
});

test("a fetcher that throws at once is a failure, not an exception", async () => {
  const result = await new Promise<{ error: unknown }>((resolve) =>
    startLoad(() => {
      throw new Error("bad");
    }, resolve),
  );
  assert.equal((result.error as Error).message, "bad");
  assert.equal(scopedSignal(), undefined, "the scope ends even when the fetcher throws");
});

test("the scope covers only calls started synchronously, and nests", () => {
  const outer = new AbortController().signal;
  const inner = new AbortController().signal;
  assert.equal(scopedSignal(), undefined);
  withSignal(outer, () => {
    assert.equal(scopedSignal(), outer);
    withSignal(inner, () => assert.equal(scopedSignal(), inner));
    assert.equal(scopedSignal(), outer);
    withSignal(undefined, () => assert.equal(scopedSignal(), undefined));
  });
  assert.equal(scopedSignal(), undefined);
});
