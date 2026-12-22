// PF4: the model list is fetched once per page load and shared. Run with `npm test`.
import { test } from "node:test";
import assert from "node:assert/strict";
import { scopedSignal, startLoad } from "./abortScope.ts";
import { shared, sharedPer } from "./shared.ts";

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

// X-66: the review queue, one load per page shown.
function counted<T>(value: (n: number) => T) {
  const calls = { n: 0 };
  const load = sharedPer(async () => {
    calls.n += 1;
    return value(calls.n);
  });
  return { calls, load };
}

test("parts asking with the same key share one load (Home and the left panel's count)", async () => {
  const { calls, load } = counted((n) => ({ load: n }));
  const [panel, home] = await Promise.all([load.get("home|org-1"), load.get("home|org-1")]);
  const later = await load.get("home|org-1"); // a card that asks after the answer arrived
  assert.equal(calls.n, 1);
  assert.deepEqual([panel, home, later], [{ load: 1 }, { load: 1 }, { load: 1 }]);
});

test("a new key (another page or organization) loads again, also when coming back", async () => {
  const { calls, load } = counted((n) => n);
  assert.equal(await load.get("home|org-1"), 1);
  assert.equal(await load.get("registry|org-1"), 2);
  assert.equal(await load.get("home|org-1"), 3, "back on Home: a fresh queue, as the panel had before");
  assert.equal(await load.get("home|org-2"), 4);
  assert.equal(calls.n, 4);
});

test("changed() makes everybody ask again and tells the subscribers", async () => {
  const { calls, load } = counted((n) => n);
  const seen: number[] = [];
  const stop = load.subscribe(() => seen.push(load.version()));
  assert.equal(await load.get("registry|org-1"), 1);
  load.changed(); // a decision was recorded
  assert.deepEqual(seen, [1]);
  const [panel, page] = await Promise.all([load.get("registry|org-1"), load.get("registry|org-1")]);
  assert.deepEqual([panel, page], [2, 2]);
  assert.equal(calls.n, 2);
  stop();
  load.changed();
  assert.deepEqual(seen, [1], "an unsubscribed part is not told");
});

test("a failed load is forgotten; a load that was replaced does not come back", async () => {
  let fail = true;
  let n = 0;
  const load = sharedPer(async () => {
    n += 1;
    if (fail) throw new Error("unavailable");
    return n;
  });
  await assert.rejects(load.get("home|org-1"));
  fail = false;
  assert.equal(await load.get("home|org-1"), 2, "the next part asks again");
  const old = load.get("review|org-1");
  load.changed();
  const fresh = load.get("review|org-1");
  assert.notEqual(old, fresh);
  assert.equal(await fresh, 4);
});

test("the shared queue load runs outside a card's cancellable scope", async () => {
  let seen: AbortSignal | undefined = new AbortController().signal;
  const load = sharedPer(async () => {
    seen = scopedSignal();
    return 1;
  });
  const cancel = startLoad(
    () => load.get("home|org-1"),
    () => undefined,
  );
  cancel();
  assert.equal(seen, undefined);
  assert.equal(await load.get("home|org-1"), 1);
});

test("a result nobody holds is dropped: a viewer's Home opened again loads again", async () => {
  const { calls, load } = counted((n) => n);
  let home = load.hold(); // a viewer's panel shows no count: only Home holds the queue
  assert.equal(await load.get("home|org-1"), 1);
  home(); // Home closes (another page opens and asks for nothing)
  home = load.hold(); // Home opens again
  assert.equal(await load.get("home|org-1"), 2, "not the queue of the earlier visit");
  home();
  home(); // letting go twice counts once
  assert.equal(calls.n, 2);
});

test("while one part still holds it, another part opened later shares the same load", async () => {
  const { calls, load } = counted((n) => n);
  const panel = load.hold();
  assert.equal(await load.get("review|org-1"), 1); // the panel asks as the page changes
  const page = load.hold(); // the page's code arrives later
  assert.equal(await load.get("review|org-1"), 1);
  panel();
  assert.equal(await load.get("review|org-1"), 1, "the page still holds it");
  page();
  assert.equal(calls.n, 1);
});
