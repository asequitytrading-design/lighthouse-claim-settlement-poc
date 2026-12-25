import assert from "node:assert/strict";
import { test } from "node:test";

import { firstPick, missingText, pickOrder, usedAs } from "./modelDependents.ts";

const m = (key: string, notice: { kind: string; cutoff_on: string | null } | null = null, status = "approved") => ({
  key,
  status,
  notice: notice && { ...notice, ended: false },
});

test("models with a notice come first, the earliest cutoff first; retired ones are not offered", () => {
  const ordered = pickOrder([
    m("small"),
    m("medium", { kind: "retiring", cutoff_on: "2027-06-30" }),
    m("alt-llama", { kind: "deprecated", cutoff_on: null }),
    m("judge", { kind: "retiring", cutoff_on: "2027-03-31" }),
    m("old", null, "retired"),
    m("embed-default"),
  ]);
  assert.deepEqual(
    ordered.map((x) => x.key),
    ["judge", "medium", "alt-llama", "embed-default", "small"],
  );
});

test("the model asked for is shown when it is offered, else the first one", () => {
  const ordered = pickOrder([m("small"), m("medium", { kind: "retiring", cutoff_on: "2027-06-30" })]);
  assert.equal(firstPick(ordered, "small"), "small");
  assert.equal(firstPick(ordered, "gone"), "medium");
  assert.equal(firstPick(ordered, null), "medium");
  assert.equal(firstPick([], "small"), null);
});

test("what a row uses the model as reads as words", () => {
  assert.equal(usedAs("follows_default"), "Follows the app's default");
  assert.equal(usedAs("default_judge"), "Default judge");
  assert.equal(usedAs("something_new"), "something_new");
});

test("parts that could not be read are named, never passed over", () => {
  assert.equal(missingText([]), null);
  assert.match(missingText(["agents", "published_prompts"])!, /^The agents and published prompts could not be read/);
  assert.match(missingText(["configurations"])!, /saved configurations could not be read/);
});

test("an unread knowledge index says what is unknown, in words, also when the agents are missing too", () => {
  assert.equal(
    missingText(["knowledge_index"]),
    "The knowledge index could not be read, so it is not known whether knowledge search still uses this model. Please try again in a minute.",
  );
  const both = missingText(["agents", "knowledge_index"])!;
  assert.match(both, /^The agents could not be read, so they are not listed\./);
  assert.match(both, /The knowledge index could not be read, so it is not known whether knowledge search still uses this model\./);
  assert.doesNotMatch(both, /knowledge_index/);
});
