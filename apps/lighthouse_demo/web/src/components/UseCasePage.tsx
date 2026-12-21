// One use case as a full page (X-28). A use case made in the app is built in five steps; each step shows whether it
// is done from what is saved, so building can stop and go on at any time. "Create use case" is the first step.
// Routes: #usecases/~new, #usecases/<use case>/<step>; a use case of the configuration files: #usecases/<name>
import { ReactNode, useEffect, useState } from "react";
import { ArrowLeft, ArrowRight, Check, Loader2 } from "lucide-react";
import { api, PromptUseCase, UseCaseList, UseCaseSettings as Settings } from "../api";
import { useAccess } from "./Access";
import { ConfigurationsPanel } from "./Configurations";
import Page, { Card } from "./Page";
import { NewPromptDialog } from "./PromptRegistry";
import { CreateUseCase, ScorersPanel, UseCaseSettings } from "./Scorers";
import { DatasetsPanel, UseCaseDetail } from "./UseCases";
import { btn, Empty, ErrorNotice } from "./ui";

export const NEW = "~new"; // never a name: names start with a letter
type Step = "describe" | "data" | "scorers" | "prompt" | "test";
const STEPS: { id: Step; label: string; hint: string }[] = [
  { id: "describe", label: "Describe", hint: "What goes in, what comes out, and what each field means." },
  { id: "data", label: "Sample data", hint: "Cases with the answers you expect. The studio can propose more of them." },
  { id: "scorers", label: "Prompt Scorers", hint: "What makes an answer good. The studio writes one from your words." },
  { id: "prompt", label: "Prompt", hint: "The instructions for the model. The starter text uses your fields." },
  { id: "test", label: "Test", hint: "Run the prompt on your sample data and see what to improve." },
];
const stepOf = (text?: string): Step => STEPS.find((s) => s.id === text)?.id ?? (text === "configurations" ? "test" : "describe"); // "configurations": links from before

type Props = {
  route: string[];
  onRoute: (parts: string[]) => void;
  onOpenPrompt: (name: string) => void;
  onOpenDataset: (name: string) => void;
  onOpenRun: (id: string) => void;
};
const Back = ({ onClick }: { onClick: () => void }) => (
  <button onClick={onClick} className={btn.back}>
    <ArrowLeft size={15} /> All use cases
  </button>
);
const Loading = () => (
  <div className="text-sm text-muted">
    <Loader2 size={14} className="inline animate-spin mr-2" />
    Loading use case…
  </div>
);

export function UseCaseRoute({ route, onRoute, onOpenPrompt, onOpenDataset, onOpenRun }: Props) {
  const { can } = useAccess();
  const name = decodeURIComponent(route[0]);
  const [list, setList] = useState<UseCaseList | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [prompting, setPrompting] = useState(false);
  useEffect(() => {
    if (name !== NEW) {
      setList(null);
      setError(null);
      api.useCaseList().then(setList).catch(setError);
    }
  }, [name]);
  const back = () => onRoute([]);
  const start = route[1] === "scorers" ? route.slice(2).map(decodeURIComponent) : [];
  const open = (useCase: string, step?: Step) => onRoute([encodeURIComponent(useCase), ...(step ? [step] : [])]);
  if (name === NEW)
    return (
      <Page title="Create use case" subtitle="Five steps from an idea to a first test" actions={<Back onClick={back} />}>
        {can("usecase.create") ? (
          <Steps at="describe">
            <CreateUseCase onCancel={back} onDone={(made) => open(made.use_case_id!, "data")} />
          </Steps>
        ) : (
          <Empty>Your role cannot create use cases. An administrator of your organization can.</Empty>
        )}
      </Page>
    );
  const managed = list?.managed.find((e) => e.use_case_id === name);
  const specs = (list?.use_cases ?? []).filter((u) => !u.error);
  const spec = specs.find((u) => u.name === name) ?? specs.find((u) => u.use_case === name);
  if (managed)
    return (
      <BuildPage
        useCase={name}
        title={managed.label ?? name}
        step={stepOf(route[1])}
        start={start}
        onStep={(s) => open(name, s)}
        onBack={back}
        onOpenPrompt={onOpenPrompt}
        onOpenDataset={onOpenDataset}
        onOpenRun={onOpenRun}
      />
    );
  return (
    <Page title={spec ? (spec.use_case ?? spec.name) : name} actions={<Back onClick={back} />}>
      <ErrorNotice error={error ?? list?.notice} className="mb-3" />
      {!list && !error && <Loading />}
      {list && !spec && !list.notice && <Empty>There is no use case called {name} in your organization.</Empty>}
      {spec && (
        <UseCaseDetail
          key={spec.name}
          u={spec}
          startTab={route[1] === "scorers" ? "scorers" : "overview"}
          startScorer={start}
          prompts={specs.filter((x) => (x.use_case ?? x.name) === (spec.use_case ?? spec.name))}
          onPick={(u) => open(u.name)}
          onOpenPrompt={onOpenPrompt}
          onOpenDataset={onOpenDataset}
          onNewPrompt={() => setPrompting(true)}
          onOpenRun={onOpenRun}
        />
      )}
      {prompting && spec && <NewPromptDialog useCase={spec.name} onClose={() => setPrompting(false)} onCreated={onOpenPrompt} />}
    </Page>
  );
}

/** The steps on the left, the open one on the right. Without ``onStep`` (nothing saved yet) the others wait. */
function Steps({
  at,
  done = {},
  onStep,
  children,
}: {
  at: Step;
  done?: Partial<Record<Step, boolean>>;
  onStep?: (s: Step) => void;
  children: ReactNode;
}) {
  const index = STEPS.findIndex((s) => s.id === at),
    next = STEPS[index + 1];
  return (
    <div className="grid lg:grid-cols-[13rem_minmax(0,1fr)] gap-6 items-start">
      <nav aria-label="Steps" className="flex lg:flex-col gap-1 overflow-x-auto">
        {STEPS.map((s, i) => (
          <button
            key={s.id}
            onClick={() => onStep?.(s.id)}
            disabled={!onStep && s.id !== at}
            aria-current={s.id === at ? "step" : undefined}
            className={`flex items-center gap-2.5 rounded-lg px-3 py-2 text-sm text-left whitespace-nowrap ${s.id === at ? "bg-sunken font-medium" : "text-muted enabled:hover:bg-sunken disabled:opacity-60"}`}
          >
            <span
              className={`grid place-items-center w-5 h-5 rounded-full text-xs shrink-0 ${done[s.id] ? "bg-ok/15 text-ok" : s.id === at ? "bg-accent text-on-accent" : "border border-line"}`}
            >
              {done[s.id] ? <Check size={12} aria-label="done" /> : i + 1}
            </span>
            {s.label}
          </button>
        ))}
      </nav>
      <section className="min-w-0 space-y-4">
        <p className="text-sm text-muted">{STEPS[index].hint}</p>
        {children}
        {onStep && next && (
          <div className="flex justify-end border-t border-line pt-4">
            <button onClick={() => onStep(next.id)} className={done[at] ? btn.primary : btn.secondary}>
              {done[at] ? `Next: ${next.label}` : `Skip to ${next.label}`} <ArrowRight size={14} />
            </button>
          </div>
        )}
      </section>
    </div>
  );
}

function BuildPage({
  useCase,
  title,
  step,
  start,
  onStep,
  onBack,
  onOpenPrompt,
  onOpenDataset,
  onOpenRun,
}: {
  useCase: string;
  title: string;
  step: Step;
  start: string[];
  onStep: (s: Step) => void;
  onBack: () => void;
  onOpenPrompt: (name: string) => void;
  onOpenDataset: (name: string) => void;
  onOpenRun: (id: string) => void;
}) {
  const [settings, setSettings] = useState<Settings | null>(null);
  const [prompt, setPrompt] = useState<PromptUseCase | null>(null);
  const [done, setDone] = useState<Partial<Record<Step, boolean>>>({});
  const [error, setError] = useState<unknown>(null);
  // each part answers for itself: one that fails leaves its step open and the others right
  const load = () => {
    const mark = (s: Step, yes: boolean) => setDone((d) => ({ ...d, [s]: yes }));
    api
      .scorers(useCase)
      .then((d) => {
        setSettings(d.settings);
        mark("describe", !!d.settings?.output_fields.length);
        mark(
          "scorers",
          d.custom.some((c) => c.approved_version),
        );
      })
      .catch(setError);
    api
      .datasetsListing()
      .then((l) =>
        mark(
          "data",
          l.datasets.some((d) => d.use_case === useCase),
        ),
      )
      .catch(setError);
    api
      .promptUseCases()
      .then((r) => {
        const p = r.use_cases.find((u) => u.name === useCase) ?? null;
        setPrompt(p);
        mark("prompt", !!p?.registered && !p.name_taken);
      })
      .catch(setError);
    api
      .configurations(useCase)
      .then((c) =>
        mark(
          "test",
          c.configurations.some((x) => x.runs.length),
        ),
      )
      .catch(setError);
  };
  useEffect(load, [useCase, step]);
  return (
    <Page title={title} actions={<Back onClick={onBack} />}>
      <ErrorNotice error={error} className="mb-3" compact />
      <Steps at={step} done={done} onStep={onStep}>
        {step === "describe" &&
          (settings ? <UseCaseSettings useCase={useCase} settings={settings} onSaved={load} /> : !error && <Loading />)}
        {step === "data" && <DatasetsPanel useCase={useCase} onOpen={onOpenDataset} onChanged={load} />}
        {step === "scorers" && <ScorersPanel useCase={useCase} onChanged={load} start={start} />}
        {step === "prompt" &&
          (prompt ? (
            <PromptStep
              prompt={prompt}
              onOpen={() => onOpenPrompt(prompt.prompt_name)}
              onCreated={() => onStep("test")}
              onCancel={onBack}
            />
          ) : (
            !error && <Loading />
          ))}
        {step === "test" && <ConfigurationsPanel useCase={useCase} onOpenRun={onOpenRun} />}
      </Steps>
    </Page>
  );
}

function PromptStep({
  prompt,
  onOpen,
  onCreated,
  onCancel,
}: {
  prompt: PromptUseCase;
  onOpen: () => void;
  onCreated: () => void;
  onCancel: () => void;
}) {
  const { can } = useAccess();
  if (prompt.name_taken)
    return (
      <Empty>The name {prompt.name} is already in use by another prompt. Choose a prompt of your organization in the Test step.</Empty>
    );
  if (prompt.prompt_hidden)
    return <Empty>This use case has a prompt that is not shared with you. Ask its owner or an administrator to share it.</Empty>;
  if (prompt.registered)
    return (
      <Card className="p-4 flex flex-wrap items-center gap-3 text-sm">
        <span className="font-medium">{prompt.name}</span>
        <span className="text-muted flex-1">
          {prompt.versions} version{prompt.versions === 1 ? "" : "s"}
        </span>
        <button onClick={onOpen} className={btn.secondary}>
          Open prompt
        </button>
      </Card>
    );
  if (!can("prompt.create")) return <Empty>No prompt yet. A developer of your organization can create it.</Empty>;
  return <NewPromptDialog inline useCase={prompt.name} onClose={onCancel} onCreated={onCreated} />;
}
