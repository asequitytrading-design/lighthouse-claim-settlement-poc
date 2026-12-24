import { describe, expect, it } from "vitest";
import { startingModel } from "./chatModel";

const models = [{ key: "small" }, { key: "app", default: true }, { key: "own" }];

describe("startingModel", () => {
  it("starts on the agent's own model", () => {
    expect(startingModel(models, "own")).toBe("own");
  });
  it("starts on the app's default when the agent has none, or one that is not offered", () => {
    expect(startingModel(models, null)).toBe("app");
    expect(startingModel(models, "retired")).toBe("app");
  });
  it("takes the first model when none is the default", () => {
    expect(startingModel([{ key: "small" }], undefined)).toBe("small");
    expect(startingModel([], "own")).toBe("");
  });
});
