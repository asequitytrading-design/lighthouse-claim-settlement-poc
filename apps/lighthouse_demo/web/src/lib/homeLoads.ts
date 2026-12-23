// Which of Home's cards ask the API for anything (PF4): decided from the feature switches and what the person may do,
// before any call starts. A switched-off feature's card never calls (its routes answer "switched off" anyway).
// `on` answers true for a feature not known yet only when the feature map itself is missing (bootstrap failed):
// then everything is shown, as the left panel does.

export type Persona = "developer" | "reviewer" | "admin";

export type HomeLoad = "queue" | "runs" | "published" | "usage" | "library" | "week" | "orgs" | "models" | "work" | "members" | "agents";

export type HomeContext = {
  on: (feature: string) => boolean;
  personas: Persona[];
  can: (permission: string) => boolean;
  org?: string | null;
};

/** The agent list Home reads: the Agent Registry, else the earlier list, else none (chat needs feature "agents"). */
export function agentSource(on: (feature: string) => boolean): "marketplace" | "agents" | null {
  if (!on("agents")) return null;
  return on("agent_marketplace") ? "marketplace" : on("agents_old") ? "agents" : null;
}

export function homeLoads({ on, personas, can, org }: HomeContext): Record<HomeLoad, boolean> {
  const is = (p: Persona) => personas.includes(p);
  return {
    queue: on("review"),
    runs: on("evals"),
    published: on("playground"),
    usage: on("observability"),
    library: (is("developer") || is("admin")) && on("scorers"),
    week: is("admin") && on("observability"),
    orgs: can("org.manage") && on("access"), // platform administrators compare organizations
    models: on("models"), // the release loop's count; the list itself is shared (useModels)
    work: is("developer") && on("usecases"),
    members: is("admin") && on("access") && !!org,
    agents: agentSource(on) != null,
  };
}

/** `on` for a feature map: unknown (no map) means on; a feature missing from a known map is on too. */
export const featureSwitch =
  (features: Record<string, boolean> | undefined) =>
  (feature: string): boolean =>
    !features || features[feature] !== false;
