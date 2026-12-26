// Who depends on a model (MM2): which models the picker offers first, and how a row says what it uses the model as.
// Pure, so it is tested without a browser.

type Pickable = { key: string; status: string; notice: { kind: string; cutoff_on: string | null; ended: boolean } | null };

/** Models that are not retired: those with a notice first (the earliest cutoff first, a deprecation after the dated
 *  ones), then the rest by name. */
export function pickOrder<T extends Pickable>(models: T[]): T[] {
  const rank = (m: T) => (m.notice ? (m.notice.cutoff_on ? 0 : 1) : 2);
  return models
    .filter((m) => m.status !== "retired")
    .sort(
      (a, b) => rank(a) - rank(b) || (a.notice?.cutoff_on ?? "").localeCompare(b.notice?.cutoff_on ?? "") || a.key.localeCompare(b.key),
    );
}

/** The model to show first: one asked for that is offered, else the first of the order. */
export function firstPick<T extends Pickable>(ordered: T[], wanted?: string | null): string | null {
  return ordered.find((m) => m.key === wanted)?.key ?? ordered[0]?.key ?? null;
}

export const USED_AS: Record<string, string> = {
  model: "Model",
  judge: "Judge",
  model_and_judge: "Model and judge",
  follows_default: "Follows the app's default",
  default_chat: "App default",
  default_app: "Environment default",
  default_judge: "Default judge",
  embeddings: "Embeddings",
};
export const usedAs = (value: string) => USED_AS[value] ?? value;

export const KIND_LABEL: Record<string, string> = {
  agent: "Agent",
  default: "Default",
  configuration: "Configuration",
  published_prompt: "Published prompt",
};

const MISSING: Record<string, string> = {
  agents: "agents",
  configurations: "saved configurations",
  published_prompts: "published prompts",
};

/** The knowledge index is not a list of dependents: the embeddings row is shown, only whether it stops retiring is
 *  unknown (X-124). */
const INDEX_UNREAD =
  "The knowledge index could not be read, so it is not known whether knowledge search still uses this model. Please try again in a minute.";

/** What could not be read, in words, or null. */
export function missingText(missing: string[]): string | null {
  const lists = missing.filter((m) => m !== "knowledge_index");
  const sentences: string[] = [];
  if (lists.length) {
    const parts = lists.map((m) => MISSING[m] ?? m);
    const list = parts.length > 1 ? `${parts.slice(0, -1).join(", ")} and ${parts[parts.length - 1]}` : parts[0];
    sentences.push(`The ${list} could not be read, so they are not listed. The list may be incomplete: please try again in a minute.`);
  }
  if (lists.length < missing.length) sentences.push(INDEX_UNREAD);
  return sentences.length ? sentences.join(" ") : null;
}
