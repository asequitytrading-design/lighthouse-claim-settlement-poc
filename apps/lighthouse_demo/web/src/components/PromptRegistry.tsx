import { PromptList } from "./registry/PromptList";
import { PromptDetail } from "./registry/PromptDetail";

export { NewPromptDialog } from "./registry/NewPromptDialog";

// MLflow-style Prompt Registry with the Lighthouse review gate: evaluate -> review -> approve -> publish.
export default function PromptRegistry({
  route,
  onRoute,
  onOpenRun,
  onTest,
}: {
  route: string[];
  onRoute: (parts: string[]) => void;
  onOpenRun: (runId: string) => void;
  onTest: (name: string, version: string) => void;
}) {
  const [name, versionParam, runParam] = route;
  return name ? (
    <PromptDetail
      name={decodeURIComponent(name)}
      version={versionParam}
      runId={runParam}
      onBack={() => onRoute([])}
      onRoute={onRoute}
      onOpenRun={onOpenRun}
      onTest={onTest}
    />
  ) : (
    <PromptList onOpen={(n, v) => onRoute([encodeURIComponent(n), ...(v ? [v] : [])])} />
  );
}
