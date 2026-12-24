// Use cases (evaluation specs) and their golden sets, read-only: how each use case is scored
// (blocking gates, weighted rubric, LLM judges, threshold) and the cases it is scored on.
// Specs are reviewed config (config/evals/*.yaml); prompt authors cannot weaken them from the app.
// A use case is an MLflow experiment (ADR-030): experiments assigned to the organization list here too,
// and administrators get a second tab with every experiment (label, assign to an organization).
import { useEffect, useState } from "react";
import { api, UseCaseList } from "../../api";
import { Tabs } from "../ui";
import { ViewProps } from "./shared";
import { ExperimentsTable } from "./ExperimentsTable";
import { UseCasesTable } from "./UseCasesTable";

export function UseCasesView(props: ViewProps) {
  const [list, setList] = useState<UseCaseList | null>(null);
  const [tab, setTab] = useState<"usecases" | "experiments">("usecases");
  const [error, setError] = useState<unknown>(null);
  const load = () => {
    api.useCaseList().then(setList).catch(setError);
  };
  useEffect(load, []);
  return (
    <div>
      {list?.can_assign && (
        <Tabs
          tabs={[
            { id: "usecases", label: "Use cases" },
            { id: "experiments", label: "All experiments" },
          ]}
          value={tab}
          onChange={setTab}
        />
      )}
      {tab === "experiments" ? (
        <ExperimentsTable onChanged={load} />
      ) : (
        <UseCasesTable {...props} list={list} loadError={error} onChanged={load} />
      )}
    </div>
  );
}
