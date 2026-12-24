/** The model a chat starts with: the agent's own (its registry entry, X-89), else the app's default. */
export function startingModel(models: { key: string; default?: boolean }[], agentModel: string | null | undefined): string {
  return (models.find((m) => m.key === agentModel) ?? models.find((m) => m.default) ?? models[0])?.key ?? "";
}
