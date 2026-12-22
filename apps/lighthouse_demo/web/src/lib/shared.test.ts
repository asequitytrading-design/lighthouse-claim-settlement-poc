// PF4: the model list is fetched once per page load and shared. Run with `npm test`.
import { test } from "node:test";
import assert from "node:assert/strict";
import { scopedSignal, startLoad } from "./abortScope.ts";
import { shared } from "./shared.ts";

test("every part that asks gets the same single fetch", async () => {
  let fetches = 0;
  const models = shared(async () => {
    fetches += 1;
    return ["m1", "m2"];
  });
  const [a, b] = await Promise.all([models.get(), models.get()]); // the shell and Home at the same time
  const c = await models.get(); // a page opened later
  assert.equal(fetches, 1);
  assert.deepEqual(
    [a, b, c],
    [
      ["m1", "m2"],
      ["m1", "m2"],
      ["m1", "m2"],
    ],
  );
  assert.deepEqual(models.peek(), ["m1", "m2"]);
});

test("a failure is not kept: the next part asks again", async () => {
  let fetches = 0;
  const models = shared(async () => {
    fetches += 1;
    if (fetches === 1) throw new Error("unavailable");
    return ["m1"];
  });
  await assert.rejects(models.get());
  assert.equal(models.peek(), undefined);
  assert.deepEqual(await models.get(), ["m1"]);
  assert.equal(fetches, 2);
});

test("a shared load started inside a card is not cancelled when that card leaves", async () => {
  let seen: AbortSignal | undefined = new AbortController().signal;
  const models = shared(async () => {
    seen = scopedSignal();
    return ["m1"];
  });
  const cancel = startLoad(
    () => models.get(),
    () => undefined,
  );
  cancel();
  assert.equal(seen, undefined, "the shared fetch runs outside the card's scope");
  assert.deepEqual(await models.get(), ["m1"]);
});
