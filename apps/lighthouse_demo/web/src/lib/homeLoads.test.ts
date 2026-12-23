// PF4: Home makes no call for a switched-off feature. Run with `npm test`.
import { test } from "node:test";
import assert from "node:assert/strict";
import { agentSource, featureSwitch, homeLoads, type HomeLoad, type Persona } from "./homeLoads.ts";

const ALL: Persona[] = ["developer", "reviewer", "admin"];
const yes = () => true;
// the features each of Home's calls reads (the API answers 404 "switched off" for any other)
const NEEDS: Record<HomeLoad, string[]> = {
  queue: ["review"],
  runs: ["evals"],
  published: ["playground"],
  usage: ["observability"],
  library: ["scorers"],
  week: ["observability"],
  orgs: ["access"],
  models: ["models"],
  work: ["usecases"],
  members: ["access"],
  agents: ["agents"],
};
const FEATURES = [...new Set(Object.values(NEEDS).flat()), "agent_marketplace", "agents_old"];

test("with everything on, a person with every persona loads every card", () => {
  const loads = homeLoads({ on: yes, personas: ALL, can: yes, org: "o1" });
  assert.ok(Object.values(loads).every(Boolean));
});

test("a switched-off feature's cards make no call", () => {
  for (const off of FEATURES) {
    const loads = homeLoads({ on: featureSwitch({ [off]: false }), personas: ALL, can: yes, org: "o1" });
    for (const [card, needs] of Object.entries(NEEDS)) {
      if (needs.includes(off)) assert.equal(loads[card as HomeLoad], false, `${card} must not load with ${off} off`);
    }
  }
});

test("with every feature off Home makes no call at all", () => {
  const off = Object.fromEntries(FEATURES.map((f) => [f, false]));
  const loads = homeLoads({ on: featureSwitch(off), personas: ALL, can: yes, org: "o1" });
  assert.deepEqual(
    Object.entries(loads).filter(([, v]) => v),
    [],
  );
});

test("the agent list follows the registry that is on", () => {
  assert.equal(agentSource(featureSwitch({})), "marketplace");
  assert.equal(agentSource(featureSwitch({ agent_marketplace: false })), "agents");
  assert.equal(agentSource(featureSwitch({ agent_marketplace: false, agents_old: false })), null);
  assert.equal(agentSource(featureSwitch({ agents: false })), null);
});

test("what a person may do decides the persona cards", () => {
  const viewer = homeLoads({ on: yes, personas: [], can: () => false, org: "o1" });
  for (const card of ["library", "week", "orgs", "work", "members"] as HomeLoad[]) assert.equal(viewer[card], false, card);
  const admin = homeLoads({ on: yes, personas: ["admin"], can: yes, org: null });
  assert.equal(admin.members, false, "no organization, no member list");
});

test("an unknown feature map (bootstrap failed) shows everything, as the left panel does", () => {
  assert.equal(featureSwitch(undefined)("evals"), true);
  assert.equal(featureSwitch({ evals: true })("review"), true);
});
