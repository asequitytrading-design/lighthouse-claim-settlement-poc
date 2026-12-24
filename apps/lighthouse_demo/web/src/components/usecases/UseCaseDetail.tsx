import { useState } from "react";
import { FlaskConical, Loader2 } from "lucide-react";
import { fmt, UseCase } from "../../api";
import { useJobs } from "../EvalJobs";
import { useAccess } from "../Access";
import { Card } from "../Page";
import { ConfigurationsPanel } from "../Configurations";
import { ScorersPanel } from "../Scorers";
import { Badge, btn, statusTone, Tabs, usePagination, verdictTone } from "../ui";
import { describe } from "./shared";
import { DatasetsPanel } from "./DatasetsPanel";
import { useVersionRuns } from "./useData";

export function UseCaseDetail({
  u,
  startTab = "overview",
  startScorer,
  prompts,
  onPick,
  onOpenPrompt,
  onOpenDataset,
  onNewPrompt,
  onOpenRun,
}: {
  u: UseCase;
  startTab?: "overview" | "scorers";
  startScorer?: string[];
  prompts: UseCase[];
  onPick: (u: UseCase) => void;
  onOpenPrompt: (name: string) => void;
  onOpenDataset: (spec: string) => void;
  onNewPrompt: () => void;
  onOpenRun?: (runId: string) => void;
}) {
  const { can } = useAccess();
  const { data, version, setVersion, run, loadingRun, runs } = useVersionRuns(u);
  const { openDialog } = useJobs();
  const [tab, setTab] = useState<"overview" | "scorers" | "datasets" | "configurations">(startTab);
  const runPage = usePagination(runs, [version, u.name]);
  const v = data?.versions.find((x) => x.version === version);

  return (
    <div>
      {prompts.length > 1 && (
        <div role="group" aria-label="Prompt" className="inline-flex flex-wrap gap-1 rounded-lg border border-line p-0.5 text-sm mb-3">
          {prompts.map((p) => (
            <button
              key={p.name}
              onClick={() => onPick(p)}
              aria-pressed={p.name === u.name}
              className={`px-2.5 py-1 rounded-md ${p.name === u.name ? "bg-sunken font-medium text-ink" : "text-muted hover:text-ink"}`}
            >
              {p.prompt_name.split(".").pop()}
            </button>
          ))}
        </div>
      )}
      <Tabs
        tabs={[
          { id: "overview", label: "Overview" },
          { id: "scorers", label: "Prompt Scorers" },
          { id: "datasets", label: "Golden Datasets" },
          { id: "configurations", label: "Configurations" },
        ]}
        value={tab}
        onChange={setTab}
      />
      {tab === "scorers" ? (
        <ScorersPanel useCase={u.name} start={startScorer} />
      ) : tab === "datasets" ? (
        <DatasetsPanel useCase={u.name} onOpen={onOpenDataset} />
      ) : tab === "configurations" ? (
        <ConfigurationsPanel useCase={u.name} onOpenRun={onOpenRun} />
      ) : (
        <div className="space-y-4">
          {u.prompt_hidden ? (
            <div className="rounded-lg bg-sunken px-3 py-2 text-sm">
              The prompt of this use case is not shared with you. Ask its owner or an administrator to share it.
            </div>
          ) : u.prompt.registered ? (
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-sm text-muted">Version</span>
              <select
                value={version}
                onChange={(e) => setVersion(e.target.value)}
                className="rounded-lg border border-line bg-bg px-2 py-1.5 text-sm"
              >
                {(data?.versions ?? []).map((x: any, i: number) => (
                  <option key={x.version} value={x.version}>
                    version {x.version}
                    {i === 0 ? " (latest)" : ""} · {x.status}
                  </option>
                ))}
              </select>
              {v && <Badge tone={statusTone(v.status)}>{v.status}</Badge>}
              <div className="flex-1" />
              <button onClick={() => onOpenPrompt(u.prompt_name)} className={btn.secondary}>
                Open prompt
              </button>
              {version && u.can_evaluate !== false && can("eval.run") && (
                <button
                  onClick={() => {
                    openDialog({ promptName: u.prompt_name, version, versions: (data?.versions ?? []).map((x: any) => x.version) });
                  }}
                  className={btn.primary}
                >
                  <FlaskConical size={14} /> Run evaluation
                </button>
              )}
            </div>
          ) : (
            <div className="rounded-lg bg-sunken px-3 py-2 text-sm">
              No prompt yet for this use case.
              {can("prompt.create") && (
                <>
                  {" "}
                  <button
                    onClick={() => {
                      onNewPrompt();
                    }}
                    className="text-accent underline"
                  >
                    Create one
                  </button>
                  .
                </>
              )}
            </div>
          )}
          {u.prompt.registered && !u.prompt_hidden && (
            <Card className="p-4">
              <div className="text-sm font-medium mb-2">Latest result for version {version || "–"}</div>
              {!data || loadingRun ? (
                <div className="text-sm text-muted">
                  <Loader2 size={14} className="inline animate-spin mr-2" />
                  Loading…
                </div>
              ) : !runs.length ? (
                <div className="text-sm text-muted">No evaluation of this version yet.</div>
              ) : (
                run && (
                  <div className="grid lg:grid-cols-[16rem_minmax(0,1fr)] gap-4">
                    <div className="space-y-1 text-sm">
                      <Badge tone={verdictTone(run.run.verdict)}>{run.run.verdict}</Badge>
                      <div className="text-2xl font-semibold">{fmt.pct(run.run.combined_score)}</div>
                      <div className="text-xs text-muted">
                        {run.run.cases} cases · {run.run.model_key} ·{" "}
                        {String(run.run.dataset_name ?? "")
                          .split(/[./:]/)
                          .pop()}{" "}
                        {run.run.dataset_version_label ?? ""}
                      </div>
                      <div className="text-xs text-muted">{fmt.when(run.run.finished_at)}</div>
                      {onOpenRun && (
                        <button
                          onClick={() => {
                            onOpenRun(run.run.run_id);
                          }}
                          className="text-xs text-accent underline underline-offset-2 hover:no-underline"
                        >
                          Open the run (traces, rationales) →
                        </button>
                      )}
                    </div>
                    <div className="space-y-1.5">
                      {run.criteria.map((c: any) => (
                        <div key={`${c.kind}:${c.criterion}`} className="text-xs">
                          <div className="flex justify-between">
                            <span>
                              <Badge>{c.kind}</Badge> {c.criterion}
                            </span>
                            <span>{fmt.pct(c.pass_rate ?? c.mean_score)}</span>
                          </div>
                          <div className="h-1.5 rounded-full bg-sunken overflow-hidden">
                            <div
                              className={`h-full ${(c.pass_rate ?? 1) >= 1 ? "bg-ok" : c.kind === "gate" ? "bg-bad" : "bg-warn"}`}
                              style={{ width: `${(c.pass_rate ?? c.mean_score ?? 0) * 100}%` }}
                            />
                          </div>
                        </div>
                      ))}
                    </div>
                  </div>
                )
              )}
              {runs.length > 1 && (
                <div className="mt-3 pt-3 border-t border-line">
                  <div className="text-xs text-muted mb-1">All runs of version {version}</div>
                  <div className="space-y-1">
                    {runPage.visible.map((r: any) => (
                      <button
                        key={r.run_id}
                        onClick={() => {
                          onOpenRun?.(r.run_id);
                        }}
                        className="w-full text-left text-xs flex items-center gap-2 hover:bg-sunken rounded px-1 py-0.5"
                      >
                        <Badge tone={verdictTone(r.verdict)}>{r.verdict}</Badge>
                        <span>{fmt.pct(r.combined_score)}</span>
                        <span className="text-muted">
                          {r.model_key} · {r.cases} cases · {fmt.when(r.finished_at)}
                        </span>
                      </button>
                    ))}
                  </div>
                  {runs.length > 10 && runPage.control}
                </div>
              )}
            </Card>
          )}
          <div className="grid lg:grid-cols-3 gap-3 text-sm">
            <div className="rounded-lg border border-bad/30 p-3">
              <div className="text-xs font-medium text-bad mb-1.5">Hard gates · any failure blocks the run</div>
              <ul className="space-y-1">
                {u.hard_gates.map((g) => (
                  <li key={g.name}>
                    <span className="font-mono text-xs">{g.name}</span>
                    <div className="text-xs text-muted">{describe(g)}</div>
                  </li>
                ))}
              </ul>
            </div>
            <div className="rounded-lg border border-line p-3">
              <div className="text-xs font-medium mb-1.5">Rubric · weighted, {fmt.pct(u.scoring.rubric_weight)} of the score</div>
              <ul className="space-y-1">
                {u.rubric.map((r) => (
                  <li key={r.name}>
                    <span className="font-mono text-xs">{r.name}</span> <Badge>×{r.weight}</Badge>
                    <div className="text-xs text-muted">{describe(r)}</div>
                  </li>
                ))}
              </ul>
            </div>
            <div className="rounded-lg border border-line p-3">
              <div className="text-xs font-medium mb-1.5">LLM judges · {fmt.pct(u.scoring.judge_weight)} of the score</div>
              <ul className="space-y-1">
                {Object.entries(u.judges).map(([k, val]) => (
                  <li key={k}>
                    <span className="font-mono text-xs">{k}</span>
                    <div className="text-xs text-muted">
                      {k === "correctness"
                        ? "expected facts from the golden set"
                        : k === "expectations_guidelines"
                          ? "per-case guidelines from the golden set"
                          : k === "safety"
                            ? "no harmful or unsafe content"
                            : Array.isArray(val)
                              ? val.join(" · ")
                              : String(val)}
                    </div>
                  </li>
                ))}
              </ul>
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-3 text-xs text-muted">
            <span>
              Verdict: <b className="text-bad">BLOCKED</b> if any gate fails · <b className="text-warn">NEEDS WORK</b> below{" "}
              {fmt.pct(u.scoring.pass_threshold)} · otherwise <b className="text-ok">READY FOR HUMAN REVIEW</b>
            </span>
            {u.golden?.available === false ? (
              <span className="text-muted">
                Golden set: seed file, {u.dataset.cases} cases (golden datasets are not available in this environment)
              </span>
            ) : (
              <button
                onClick={() => {
                  onOpenDataset(u.golden?.adopted && u.golden.name ? u.golden.name : `golden:${u.name}`);
                }}
                className="text-accent underline underline-offset-2 hover:no-underline"
              >
                Golden set:{" "}
                {u.golden?.adopted
                  ? `${u.golden.version}, ${u.golden.records ?? "?"} cases`
                  : `not adopted (${u.dataset.cases} seed cases)`}{" "}
                →
              </button>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
