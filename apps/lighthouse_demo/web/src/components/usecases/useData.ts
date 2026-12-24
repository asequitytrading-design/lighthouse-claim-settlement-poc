import { useEffect, useState } from "react";
import { api, DatasetInfo, DatasetVersion, ExperimentList, UseCase, UseCaseShape } from "../../api";
import { usePageState } from "../ui";

/** One page of the experiments for a search, read again when ``round`` changes. */
export function useExperiments(q: string, pager: ReturnType<typeof usePageState>, round: number) {
  const [data, setData] = useState<ExperimentList | null>(null);
  const [error, setError] = useState<unknown>(null);
  useEffect(() => {
    let current = true; // a slower answer to an older search is ignored
    const timer = setTimeout(
      () => {
        api
          .experiments(q, pager.size, pager.offset)
          .then((d) => {
            if (current) {
              setData(d);
              setError(null);
            }
          })
          .catch((e) => {
            if (current) setError(e);
          });
      },
      q ? 250 : 0,
    );
    return () => {
      current = false;
      clearTimeout(timer);
    };
  }, [q, pager.size, pager.offset, round]);
  return { data, error };
}

/** The datasets listing for a use case's panel; ``load`` reads it again after an upload. */
export function useUseCaseDatasets(useCase: string) {
  const [listing, setListing] = useState<{ datasets: DatasetInfo[]; use_cases: UseCaseShape[] } | null>(null);
  const [error, setError] = useState<unknown>(null);
  const load = () => {
    api
      .datasetsListing()
      .then((l) => {
        setListing(l);
        setError(l.notice ?? null);
      })
      .catch(setError);
  };
  useEffect(load, [useCase]);
  return { listing, error, load };
}

/** A use case's prompt versions, the chosen one and the latest run of it. */
export function useVersionRuns(u: UseCase) {
  const [data, setData] = useState<{ versions: any[]; eval_runs: any[] } | null>(null);
  const [version, setVersion] = useState<string>("");
  const [run, setRun] = useState<any>(null);
  const [loadingRun, setLoadingRun] = useState(false);
  useEffect(() => {
    if (!u.prompt.registered || u.prompt_hidden) return;
    api
      .promptVersions(u.prompt_name)
      .then((d) => {
        setData(d);
        setVersion(d.versions[0]?.version ?? "");
      })
      .catch(() => setData({ versions: [], eval_runs: [] }));
  }, [u.name]);
  const runs = (data?.eval_runs ?? []).filter((r) => String(r.prompt_version) === version);
  useEffect(() => {
    setRun(null);
    if (!runs[0]) return;
    setLoadingRun(true);
    api
      .evalRun(runs[0].run_id)
      .then(setRun)
      .catch(() => setRun(null))
      .finally(() => setLoadingRun(false));
  }, [version, data]);
  return { data, version, setVersion, run, loadingRun, runs };
}

/** Every dataset with the use cases and record shapes the page offers; ``load`` reads them again. */
export function useAllDatasets() {
  const [datasets, setDatasets] = useState<DatasetInfo[] | null>(null);
  const [useCases, setUseCases] = useState<UseCase[]>([]);
  const [shapes, setShapes] = useState<UseCaseShape[]>([]);
  const [error, setError] = useState<unknown>(null);
  const load = () => {
    api
      .datasetsListing()
      .then((r) => {
        setDatasets(r.datasets);
        setShapes(r.use_cases);
        setError(r.notice ?? null);
      })
      .catch((e) => setError(e));
    api
      .useCases()
      .then(setUseCases)
      .catch(() => {});
  };
  useEffect(load, []);
  return { datasets, useCases, shapes, error, setError, load };
}

/** A dataset's versions, with the two newest comparable ones picked. */
export function useDatasetVersions(name: string) {
  const [versions, setVersions] = useState<DatasetVersion[] | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [picked, setPicked] = useState<string[]>([]); // version refs: v<n> own snapshot, d<n> Delta
  useEffect(() => {
    api
      .datasetVersions(name)
      .then((v) => {
        setVersions(v);
        setPicked(
          v
            .filter((x) => x.ref)
            .slice(0, 2)
            .map((x) => x.ref as string)
            .reverse(),
        );
      })
      .catch((e) => setError(e));
  }, [name]);
  return { versions, error, setError, picked, setPicked };
}
