import assert from "node:assert/strict";
import { test } from "node:test";
import { startingModel } from "./chatModel.ts";

const models = [{ key: "small" }, { key: "app", default: true }, { key: "own" }];

test("a chat starts on the agent's own model", () => {
  assert.equal(startingModel(models, "own"), "own");
});

test("it starts on the app's default when the agent has none, or one that is not offered", () => {
  assert.equal(startingModel(models, null), "app");
  assert.equal(startingModel(models, "retired"), "app");
});

test("it takes the first model when none is the default", () => {
  assert.equal(startingModel([{ key: "small" }], undefined), "small");
  assert.equal(startingModel([], "own"), "");
});
