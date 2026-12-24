export type Tab = "template" | "compare" | "evals" | "review" | "details";

export const STATUS_FILTERS = ["all", "published", "approved", "pending review", "rejected", "retired"] as const;

export const PROMPT_VIEWS = ["all", "published", "retired"]; // used until config/lifecycle.yaml's choices arrive (ADR-037)
