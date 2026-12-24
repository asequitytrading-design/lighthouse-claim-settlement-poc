import { UseCase } from "../../api";

export const describe = (c: Record<string, any>) => {
  switch (c.type) {
    case "json_object":
      return "output is one JSON object";
    case "required_fields":
      return `has keys: ${(c.fields ?? []).join(", ")}`;
    case "field_equals":
      return `${c.field} = "${c.value}"`;
    case "expected_fields":
      return "fields match the golden expectations";
    case "field_type":
      return `${c.field} is a ${c.kind}`;
    case "regex_absent":
      return `${c.field} has no match for /${c.pattern}/`;
    case "no_input_identifier_echo":
      return "no identifiers from the input repeated";
    default:
      return Object.entries(c)
        .filter(([k]) => !["name", "type", "weight"].includes(k))
        .map(([k, v]) => `${k}: ${v}`)
        .join("; ");
  }
};

// Use cases as a table (one row each: prompt, golden set, scorers, latest result); a row opens a
// detail modal with a version selector (default: the latest version): its latest result and runs
// next to the scoring rules. Two queries for the whole list, so it stays fast as use cases grow.
export type UseCaseGroup = { name: string; prompts: UseCase[] };

// A use case is one MLflow experiment and can have several prompts, each with its own golden set and scoring (ADR-033).
export function byUseCase(specs: UseCase[]): UseCaseGroup[] {
  const groups = new Map<string, UseCase[]>();
  for (const s of specs) groups.set(s.use_case ?? s.name, [...(groups.get(s.use_case ?? s.name) ?? []), s]);
  return Array.from(groups, ([name, prompts]) => ({ name, prompts })).sort((a, b) => a.name.localeCompare(b.name));
}

export type ViewProps = { onRoute: (parts: string[]) => void; onOpenPrompt: (name: string) => void };

export const KIND = { spec: "use case", system: "platform", external: "outside the platform" } as const;

export const STATUS_VIEWS = ["all", "active", "retired"]; // used until config/lifecycle.yaml's choices arrive (ADR-037)
