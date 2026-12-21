// Scorers (X-27): every check of the organization with its use case, status and latest pass rate. Creating and
// changing happen in the studio on the use case's page; here one picks the use case first (#scorers/~new).
import { RowButton } from "./a11y";
import { head } from "./a11y";
import { useEffect, useState } from "react";
import {
  AlertTriangle,
  ArrowLeft,
  ChevronRight,
  ClipboardCheck,
  Loader2,
  Plus,
  Search,
  SlidersHorizontal,
  Sparkles,
  UserRound,
} from "lucide-react";
import { api, fmt, LibraryScorer, ScorerLibrary } from "../api";
import { useAccess } from "./Access";
import Page, { Card } from "./Page";
import { Badge, btn, Empty, ErrorNotice, IconButton, OpenButton, Stat, usePagination } from "./ui";

const KIND = { gate: "Hard gate", rubric: "Rubric criterion", judge: "LLM judge" } as const;
const SOURCE = { custom: "Created here", configured: "From the configuration", built_in: "Always on" } as const;
const TONE: Record<string, string> = { approved: "ok", rejected: "bad", draft: "warn" };
const LOW = 0.8;
const isLow = (s: LibraryScorer) => s.pass_rate != null && (s.kind === "gate" ? s.pass_rate < 1 : s.pass_rate < LOW);
type Show = "all" | "custom" | "draft" | "low";
type Props = {
  route: string[];
  onRoute: (parts: string[]) => void;
  onOpenUseCase: (...parts: string[]) => void;
  onOpenRun: (id: string) => void;
};

export function ScorerLibraryPage({ route, onRoute, onOpenUseCase, onOpenRun }: Props) {
  const { can, canOwn } = useAccess();
  const [data, setData] = useState<ScorerLibrary | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [q, setQ] = useState("");
  const [useCase, setUseCase] = useState("");
  const [kind, setKind] = useState("");
  const [show, setShow] = useState<Show>("all");
  useEffect(() => {
    api.scorerLibrary().then(setData).catch(setError);
  }, []);
  const all = data?.scorers ?? [];
  const tests: Record<Show, (s: LibraryScorer) => boolean> = {
    all: () => true,
    custom: (s) => s.source === "custom",
    draft: (s) => s.status === "draft",
    low: isLow,
  };
  const needle = q.trim().toLowerCase();
  const rows = all.filter(
    (s) =>
      tests[show](s) &&
      (!useCase || s.use_case === useCase) &&
      (!kind || s.kind === kind) &&
      `${s.name} ${s.use_case} ${s.use_case_label}`.toLowerCase().includes(needle),
  );
  const page = usePagination(rows, [q, useCase, kind, show]);
  if (route[0] === "~new")
    return (
      <ChooseUseCase data={data} error={error} onBack={() => onRoute([])} onChoose={(name) => onOpenUseCase(name, "scorers", "~new")} />
    );

  const open = (s: LibraryScorer) =>
    s.source === "custom"
      ? onOpenUseCase(s.use_case, "scorers", s.name)
      : s.source === "built_in"
        ? onOpenUseCase(s.use_case, "scorers")
        : onOpenUseCase(s.use_case);
  const card = (id: Show, label: string, icon: any, tone?: "warn" | "bad") => {
    const count = all.filter(tests[id]).length;
    return <Stat icon={icon} label={label} value={data ? count : "–"} tone={count ? tone : undefined} onClick={() => setShow(id)} />;
  };
  const select = "rounded-lg border border-line bg-bg px-2 py-1.5 text-sm";
  const useCases = Array.from(new Map(all.map((s) => [s.use_case, s.use_case_label])));
  return (
    <Page
      title="Prompt Scorers"
      subtitle="What every answer is checked for"
      info={
        <>
          <span className="block">
            A <b>hard gate</b> blocks a version, a <b>rubric criterion</b> is a fixed rule with a weight, an <b>LLM judge</b> is a second
            model.
          </span>
          <span className="block">
            Prompt scorers created here need a person's approval before they count. The pass rate is from the latest run that used the
            prompt scorer.
          </span>
        </>
      }
      actions={
        canOwn("scorer.create") && (
          <button onClick={() => onRoute(["~new"])} className={btn.primary}>
            <Plus size={14} /> Create prompt scorer
          </button>
        )
      }
    >
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-3 mb-4">
        {card("all", "All prompt scorers", SlidersHorizontal)}
        {card("custom", "Created here", UserRound)}
        {card("draft", "Waiting for approval", ClipboardCheck, "warn")}
        {card("low", "Low pass rate", AlertTriangle, "bad")}
      </div>
      <div className="flex flex-wrap items-center gap-2 mb-3">
        <div className="relative max-w-full">
          <Search size={14} className="absolute left-2.5 top-2.5 text-muted" />
          <input
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="Search prompt scorers"
            aria-label="Search prompt scorers"
            className="rounded-lg border border-line bg-bg pl-8 pr-3 py-1.5 text-sm w-64"
          />
        </div>
        <select value={useCase} onChange={(e) => setUseCase(e.target.value)} aria-label="Use case" className={select}>
          <option value="">All use cases</option>
          {useCases.map(([name, label]) => (
            <option key={name} value={name}>
              {label}
            </option>
          ))}
        </select>
        <select value={kind} onChange={(e) => setKind(e.target.value)} aria-label="Type" className={select}>
          <option value="">All types</option>
          {Object.entries(KIND).map(([k, label]) => (
            <option key={k} value={k}>
              {label}
            </option>
          ))}
        </select>
        <select value={show} onChange={(e) => setShow(e.target.value as Show)} aria-label="Show" className={select}>
          <option value="all">Any status</option>
          <option value="custom">Created here</option>
          <option value="draft">Waiting for approval</option>
          <option value="low">Low pass rate</option>
        </select>
      </div>
      <ErrorNotice error={error ?? data?.notice} className="mb-3" />
      <Card className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead className="text-xs text-muted">
            <tr>
              {["Prompt scorer", "Use case", "Type", "Status", "Latest pass rate", "Actions"].map((h) => (
                <th key={h} className="text-left font-medium px-3 py-2 whitespace-nowrap">
                  {head(h)}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {!data && !error && (
              <tr>
                <td colSpan={6} className="px-3 py-3 text-muted">
                  <Loader2 size={14} className="inline animate-spin mr-2" />
                  Loading prompt scorers…
                </td>
              </tr>
            )}
            {page.visible.map((s) => (
              <tr
                key={`${s.use_case}/${s.source}/${s.kind}/${s.name}`}
                onClick={() => open(s)}
                className="border-t border-line cursor-pointer hover:bg-sunken"
              >
                <td className="px-3 py-2 font-mono text-xs">
                  <RowButton>{s.name}</RowButton>
                </td>
                <td className="px-3 py-2">{s.use_case_label}</td>
                <td className="px-3 py-2 whitespace-nowrap">{KIND[s.kind]}</td>
                <td className="px-3 py-2 whitespace-nowrap">
                  {s.source === "custom" ? (
                    <span className="inline-flex items-center gap-1.5">
                      v{s.latest_version} <Badge tone={TONE[s.status]}>{s.status}</Badge>
                      {s.approved_version && s.approved_version !== s.latest_version ? (
                        <span className="text-xs text-muted">v{s.approved_version} approved</span>
                      ) : null}
                    </span>
                  ) : (
                    <span className="text-xs text-muted">{SOURCE[s.source]}</span>
                  )}
                </td>
                <td className="px-3 py-2 whitespace-nowrap">
                  {s.pass_rate == null ? (
                    <span className="text-xs text-muted">not run yet</span>
                  ) : (
                    <button
                      onClick={(e) => {
                        e.stopPropagation();
                        onOpenRun(s.run_id!);
                      }}
                      title={`Open the run of ${fmt.when(s.run_at)}`}
                      className="inline-flex items-center gap-1.5 underline underline-offset-2 hover:no-underline"
                    >
                      <span className={isLow(s) ? "text-bad font-medium" : ""}>{fmt.pct(s.pass_rate)}</span>
                      <span className="text-xs text-muted">{s.cases} records</span>
                    </button>
                  )}
                </td>
                <td className="px-3 py-1.5 text-right whitespace-nowrap">
                  <span className="inline-flex gap-1">
                    {s.source === "custom" && (can("scorer.edit") || (s.own && canOwn("scorer.edit"))) && canOwn("studio.use") && (
                      <IconButton
                        icon={Sparkles}
                        label={`Change ${s.name} in Prompt Scorer Studio`}
                        tip="Change in Prompt Scorer Studio"
                        onClick={() => onOpenUseCase(s.use_case, "scorers", s.name, "change")}
                      />
                    )}
                    <OpenButton
                      name={s.name}
                      tip={s.source === "custom" ? "Open: versions, examples and results" : "Open the use case's prompt scorers"}
                      onClick={() => open(s)}
                    />
                  </span>
                </td>
              </tr>
            ))}
            {data && !rows.length && (
              <tr>
                <td colSpan={6}>
                  <Empty>
                    {all.length
                      ? "No prompt scorers match."
                      : "No prompt scorers yet. Create a use case first; it starts with the ones that are always on."}
                  </Empty>
                </td>
              </tr>
            )}
          </tbody>
        </table>
        {page.control}
      </Card>
    </Page>
  );
}

function ChooseUseCase({
  data,
  error,
  onBack,
  onChoose,
}: {
  data: ScorerLibrary | null;
  error: unknown;
  onBack: () => void;
  onChoose: (name: string) => void;
}) {
  const page = usePagination(data?.use_cases ?? [], []);
  return (
    <Page
      title="Create prompt scorer"
      subtitle="Which use case should it check?"
      actions={
        <button onClick={onBack} className={btn.back}>
          <ArrowLeft size={15} /> All prompt scorers
        </button>
      }
    >
      <ErrorNotice error={error ?? data?.notice} className="mb-3" />
      <Card className="max-w-2xl">
        {!data && !error && (
          <div className="p-4 text-sm text-muted">
            <Loader2 size={14} className="inline animate-spin mr-2" />
            Loading use cases…
          </div>
        )}
        {page.visible.map((u) => (
          <button
            key={u.name}
            onClick={() => onChoose(u.name)}
            className="w-full flex items-center gap-3 px-4 py-3 text-left text-sm border-b border-line hover:bg-sunken"
          >
            <span className="flex-1 min-w-0">
              <span className="font-medium">{u.label}</span>
              {u.label !== u.name && <span className="text-xs text-muted font-mono ml-2">{u.name}</span>}
            </span>
            <ChevronRight size={14} className="text-muted" />
          </button>
        ))}
        {data && !data.use_cases.length && <Empty>No use case yet. Create one on the Use cases page.</Empty>}
        {page.control}
      </Card>
    </Page>
  );
}
