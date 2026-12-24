import { PromptVersion } from "../../api";

export function Lifecycle({ version, runs }: { version: PromptVersion; runs: any[] }) {
  const ready = runs.some((r) => String(r.verdict).startsWith("READY"));
  const decided = version.review?.decision;
  const steps: [string, boolean, string][] = [
    ["Registered", true, `version ${version.version}`],
    [
      "Evaluated",
      runs.length > 0,
      runs.length ? (ready ? "ready" : `${runs.length} run${runs.length > 1 ? "s" : ""}, none ready`) : "not yet",
    ],
    ["Reviewed", !!decided, decided ? `${decided} by ${version.review?.reviewer}` : "not yet"],
    ["Published", version.status === "published", version.status === "published" ? "in use" : "not yet"],
  ];
  return (
    <div className="grid grid-cols-2 lg:grid-cols-4 gap-2 mb-4">
      {steps.map(([label, done, detail], i) => (
        <div
          key={label}
          className={`rounded-lg border px-3 py-2 ${done ? (label === "Reviewed" && decided === "rejected" ? "border-bad/40 bg-bad/5" : "border-ok/40 bg-ok/5") : "border-line"}`}
        >
          <div className="text-xs text-muted">
            {i + 1}. {label}
          </div>
          <div className="text-sm truncate" title={detail}>
            {detail}
          </div>
        </div>
      ))}
    </div>
  );
}
