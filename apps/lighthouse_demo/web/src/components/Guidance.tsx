// Plain-language guidance while a use case is built (X-26): advice only, a person always decides.
import { ReactNode } from "react";
import { AlertTriangle, CheckCircle2, Info } from "lucide-react";
import { ScorerTrial } from "../api";

type Level = ScorerTrial["level"];
const STYLE: Record<Level, string> = {
  ok: "bg-ok/10 text-ok",
  warn: "bg-warn/10 text-warn",
  bad: "bg-bad/10 text-bad",
  none: "bg-sunken text-muted",
};

export function Advice({ level = "warn", children }: { level?: Level; children: ReactNode }) {
  const Icon = level === "ok" ? CheckCircle2 : level === "none" ? Info : AlertTriangle;
  return (
    <div className={`rounded-lg px-3 py-2 text-sm flex gap-2 ${STYLE[level]}`}>
      <Icon size={15} className="shrink-0 mt-0.5" />
      <div className="min-w-0 flex-1 break-words">{children}</div>
    </div>
  );
}

/** Whether the scorer accepts the correct answers of the use case's own records. */
export function TrialResult({ trial }: { trial: ScorerTrial }) {
  return (
    <Advice level={trial.level}>
      <div>{trial.message}</div>
      {trial.failures.length > 0 && (
        <ul className="mt-1.5 space-y-1 text-xs text-ink">
          {trial.failures.map((f) => (
            <li key={f.case_id}>
              <span className="font-medium">{f.case_id}</span>: “{f.answer}” <span className="text-muted">{f.rationale}</span>
            </li>
          ))}
        </ul>
      )}
    </Advice>
  );
}
