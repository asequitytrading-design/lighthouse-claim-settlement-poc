import { useEffect, useState } from "react";
import { api, PromptSummary, PromptVersions, StatusFilters } from "../../api";
import { useJobs } from "../EvalJobs";

/** The prompt list and the filters the server offers, loaded once; ``reload`` reads the list again after a change. */
export function usePromptList() {
  const [prompts, setPrompts] = useState<PromptSummary[] | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [seesAll, setSeesAll] = useState(true);
  const [filters, setFilters] = useState<StatusFilters | undefined>(undefined);
  // A prompt the app cannot read comes back as {name, short_name, error} without version lists: default them.
  useEffect(() => {
    api
      .promptsPage()
      .then((r) => {
        setFilters(r.filters);
        setSeesAll(r.sees_all !== false);
        setPrompts(
          r.prompts.map((p) => ({ ...p, approved_versions: p.approved_versions ?? [], pending_versions: p.pending_versions ?? [] })),
        );
      })
      .catch((e) => {
        setPrompts([]);
        setError(e);
      });
  }, []);
  const reload = () =>
    api
      .prompts()
      .then((ps) =>
        setPrompts(ps.map((p) => ({ ...p, approved_versions: p.approved_versions ?? [], pending_versions: p.pending_versions ?? [] }))),
      )
      .catch((e) => setError(e));
  return { prompts, filters, seesAll, error, setError, reload };
}

/** One prompt with its versions and runs; read again when a run of this prompt finishes. */
export function usePromptVersions(name: string, jobs: ReturnType<typeof useJobs>["jobs"]) {
  const [data, setData] = useState<PromptVersions | null>(null);
  const [error, setError] = useState<unknown>(null);

  const load = () =>
    api
      .promptVersions(name)
      .then(setData)
      .catch((e) => setError(e));
  useEffect(() => {
    load();
  }, [name]);
  const promptJobs = jobs.filter((j) => j.prompt_name === name);
  const doneCount = promptJobs.filter((j) => j.done).length;
  useEffect(() => {
    if (doneCount) load();
  }, [doneCount]); // a run finished: show it
  return { data, error, load, promptJobs };
}
