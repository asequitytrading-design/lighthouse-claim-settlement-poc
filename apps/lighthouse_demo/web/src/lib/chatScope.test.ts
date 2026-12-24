import assert from "node:assert/strict";
import { test } from "node:test";

import { chatScope } from "./chatScope.ts";

test("after Back the next message goes to the conversation on screen", () => {
  const chat = chatScope();
  assert.equal(chat.show("a"), true);
  assert.equal(chat.show("b"), true);
  assert.equal(chat.show("a"), true); // browser Back
  assert.equal(chat.session, "a");
  assert.equal(chat.show(null), true); // and back to no conversation at all
  assert.equal(chat.session, null);
});

test("the first view counts as a change, the same conversation again does not", () => {
  const chat = chatScope();
  assert.equal(chat.show(null), true);
  assert.equal(chat.show(null), false);
});

test("a new conversation that gets its ID stays on screen", () => {
  const chat = chatScope();
  chat.show(null);
  const mine = chat.hold();
  chat.adopt("new"); // told by the reply's stream
  assert.equal(chat.show("new"), false); // the address follows: nothing is loaded again
  assert.equal(mine(), true);
});

test("late answers of another conversation are not for this view", () => {
  const chat = chatScope();
  chat.show("a");
  const late = chat.hold();
  chat.show("b");
  assert.equal(late(), false);
  chat.show("a"); // back again: the earlier work still belongs to the view that was left
  assert.equal(late(), false);
  assert.equal(chat.hold()(), true);
});
