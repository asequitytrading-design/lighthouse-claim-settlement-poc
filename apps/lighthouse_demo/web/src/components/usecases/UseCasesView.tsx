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
