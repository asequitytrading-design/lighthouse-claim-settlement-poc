import assert from "node:assert/strict";
import { test } from "node:test";

import { csrfHeaders, sendChange } from "./csrf.ts";

/** A server that answers with each status in turn; `issues` is the token its first answer sets. */
function server(statuses: number[], issues?: string, start = "") {
  let cookies = start;
  const sent: (string | undefined)[] = [];
  const send = async (_path: string, init: RequestInit) => {
    sent.push((init.headers as Record<string, string>)["X-Lighthouse-CSRF"]);
    if (issues && sent.length === 1) cookies = `lh_csrf=${issues}`;
    return new Response("{}", { status: statuses[sent.length - 1] });
  };
  return { sent, send, cookies: () => cookies };
}

const post = { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" };

test("the token is read from the cookie", () => {
  assert.deepEqual(csrfHeaders("a=1; lh_csrf=t%3D1"), { "X-Lighthouse-CSRF": "t=1" });
  assert.deepEqual(csrfHeaders("a=1"), {});
});

test("a change that started the session is sent again with the new token", async () => {
  const s = server([403, 200], "fresh");
  const response = await sendChange("/api/me/org", post, s.send, s.cookies);
  assert.equal(response.status, 200);
  assert.deepEqual(s.sent, [undefined, "fresh"]);
});

test("a refusal that brought no new token is not sent again", async () => {
  const s = server([403], undefined, "lh_csrf=same");
  assert.equal((await sendChange("/api/me/org", post, s.send, s.cookies)).status, 403);
  assert.deepEqual(s.sent, ["same"]);
});

test("a change that went through is not sent again, whatever the cookie did", async () => {
  const s = server([200], "rotated", "lh_csrf=old");
  await sendChange("/api/me/org", post, s.send, s.cookies);
  assert.deepEqual(s.sent, ["old"]);
});

test("it is sent twice at most", async () => {
  const s = server([403, 403], "fresh");
  assert.equal((await sendChange("/api/me/org", post, s.send, s.cookies)).status, 403);
  assert.equal(s.sent.length, 2);
});
