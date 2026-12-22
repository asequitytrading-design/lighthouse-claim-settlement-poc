// PF6: a page's code that fails to load is tried once more, then reported as PageLoadFailed. Run with `npm test`.
import { test } from "node:test";
import assert from "node:assert/strict";
import { PageLoadFailed, retryImport } from "./lazyRetry.ts";

const noWait = { sleep: async () => undefined };

test("a page that loads is loaded once", async () => {
  let calls = 0;
  const page = await retryImport(async () => {
    calls += 1;
    return { default: "Page" };
  }, noWait);
  assert.deepEqual(page, { default: "Page" });
  assert.equal(calls, 1);
});

test("one failed fetch is tried again after the wait", async () => {
  let calls = 0;
  const waited: number[] = [];
  const page = await retryImport(
    async () => {
      calls += 1;
      if (calls === 1) throw new TypeError("Failed to fetch dynamically imported module");
      return "Page";
    },
    { wait: 250, sleep: async (ms) => void waited.push(ms) },
  );
  assert.equal(page, "Page");
  assert.equal(calls, 2);
  assert.deepEqual(waited, [250]);
});

test("a chunk that stays missing becomes PageLoadFailed with its cause", async () => {
  let calls = 0;
  const missing = new TypeError("Failed to fetch dynamically imported module: /assets/Evals-old.js");
  await assert.rejects(
    retryImport(async () => {
      calls += 1;
      throw missing;
    }, noWait),
    (error: unknown) => error instanceof PageLoadFailed && error.cause === missing,
  );
  assert.equal(calls, 2, "one retry, no more");
});
