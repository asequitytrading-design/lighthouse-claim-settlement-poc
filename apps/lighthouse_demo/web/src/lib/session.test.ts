// X-69: a session that ends while a page is open sends the person to the sign-in page. Run with `npm test`.
import { test } from "node:test";
import assert from "node:assert/strict";
import { afterCheck, onSessionEnd, reportRefused, resetSessionForTests, safeNext, sessionChecked, signInUrl } from "./session.ts";

test("only a refusal for a missing sign-in reports the session's end", () => {
  resetSessionForTests();
  const seen: string[] = [];
  onSessionEnd((why) => seen.push(why));
  reportRefused(403, "not_signed_in"); // allowed in, not allowed this: not a session end
  reportRefused(401, "access_denied");
  reportRefused(500, undefined);
  assert.deepEqual(seen, []);
  reportRefused(401, "not_signed_in");
  assert.deepEqual(seen, ["refused"]);
});

test("ten refused calls at once check the session once, and again after the check", () => {
  resetSessionForTests();
  let checks = 0;
  onSessionEnd(() => (checks += 1));
  for (let n = 0; n < 10; n++) reportRefused(401, "not_signed_in");
  assert.equal(checks, 1);
  sessionChecked(); // still signed in: a later refusal is reported again
  reportRefused(401, "not_signed_in");
  assert.equal(checks, 2);
});

test("an unsubscribed listener hears nothing", () => {
  resetSessionForTests();
  let heard = 0;
  const stop = onSessionEnd(() => (heard += 1));
  stop();
  reportRefused(401, "not_signed_in");
  assert.equal(heard, 0);
});

test("the way back is a path on this app only", () => {
  assert.equal(safeNext("/#registry"), "/#registry");
  assert.equal(safeNext("/?x=1#datasets/abc"), "/?x=1#datasets/abc");
  for (const bad of ["https://evil.example/", "//evil.example/x", "/\\evil.example", "javascript:alert(1)", "", null, undefined])
    assert.equal(safeNext(bad as any), "/", String(bad));
  assert.equal(safeNext("/" + "a".repeat(600)).length, 512);
});

test("the sign-in address carries the reason and the page the person was on", () => {
  const url = signInUrl({ pathname: "/", search: "", hash: "#usecases/claim_intake_triage" });
  const q = new URLSearchParams(url.split("?")[1]);
  assert.ok(url.startsWith("/signin?"));
  assert.equal(q.get("error"), "not_signed_in");
  assert.equal(q.get("next"), "/#usecases/claim_intake_triage");
  // already on the sign-in page: back to the start, never to the sign-in page itself
  assert.equal(new URLSearchParams(signInUrl({ pathname: "/signin", search: "?error=x", hash: "" }).split("?")[1]).get("next"), "/");
});

test("after the check: sign in when the session is gone, reload for another person, otherwise stay", () => {
  const ann = { signed_in: true, access_mode: "enforce", principal: { principal_id: "ann" } };
  const bob = { signed_in: true, access_mode: "enforce", principal: { principal_id: "bob" } };
  const gone = { signed_in: false, access_mode: "enforce" };
  assert.equal(afterCheck(ann, gone, false), "sign_in");
  assert.equal(afterCheck(ann, bob, false), "reload"); // another person signed in elsewhere: never show them ann's page
  assert.equal(afterCheck(ann, ann, false), "stay"); // refused for another reason
  assert.equal(afterCheck(ann, { signed_in: false, access_mode: "audit" }, false), "stay"); // audit sends nobody away
  assert.equal(afterCheck(null, bob, false), "stay"); // nobody was signed in before: nothing to protect
  assert.equal(afterCheck(ann, gone, true), "stay"); // already on the sign-in page: keep its way back
});
