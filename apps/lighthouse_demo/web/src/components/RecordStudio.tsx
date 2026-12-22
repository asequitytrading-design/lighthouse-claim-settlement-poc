// The studio's part of the dataset review (US9, ADR-030): proposes records per scenario from the sample and the
// dataset. Proposals join the review list unpicked; the developer edits, picks or removes them like uploaded ones.
import { useEffect, useRef, useState } from "react";
import { Loader2, Sparkles } from "lucide-react";
import { api, DatasetRecord, ReviewedRecord, StudioInfo } from "../api";
import { RunningInBackground, useJob } from "./Activity";
import { btn, ErrorNotice } from "./ui";

export function RecordStudio({
  useCase,
  dataset,
  sample,
  drafted,
  disabled,
  onDrafted,
  onBusy,
}: {
  useCase: string;
  dataset?: string;
  sample: DatasetRecord[];
  drafted: DatasetRecord[];
  disabled: boolean;
  onDrafted: (records: ReviewedRecord[]) => void;
  onBusy: (busy: boolean) => void;
}) {
  const [info, setInfo] = useState<StudioInfo["records"] | null>(null);
  const [chosen, setChosen] = useState<string[]>([]);
  const [count, setCount] = useState(2);
  const [wish, setWish] = useState("");
  const [now, setNow] = useState<string | null>(null); // label of the scenario being written
  const [jobId, setJobId] = useState<string | null>(null); // the scenario's draft running in the background (Q8)
  const { job } = useJob(now ? jobId : null);
  const [said, setSaid] = useState<{ label: string; text: string; notes: string[] }[]>([]);
  const [error, setError] = useState<unknown>(null);
  const stop = useRef(false);
  useEffect(() => {
    stop.current = false;
    api
      .studio(useCase)
      .then((s) => setInfo(s.records))
      .catch(setError);
    return () => {
      stop.current = true;
    };
  }, [useCase]);

  // one call per scenario: what is done stays when a later one fails or the developer stops
  const draft = async () => {
    const all = [...drafted];
    stop.current = false;
    setError(null);
    setSaid([]);
    onBusy(true);
    try {
      for (const scenario of info!.scenarios.filter((s) => chosen.includes(s.name))) {
        if (stop.current) break;
        setNow(scenario.label);
        const found = await api.studioRecords(
          useCase,
          { scenario: scenario.name, count, dataset, records: sample, drafted: all.slice(-100), request: wish.trim() },
          setJobId,
        );
        all.push(...found.records.map((r) => r.record));
        if (found.records.length) onDrafted(found.records);
        const missing =
          found.status === "cannot"
            ? ""
            : found.records.length < found.asked
              ? ` ${found.records.length} of ${found.asked} records were usable.`
              : "";
        setSaid((s) => [...s, { label: scenario.label, text: `${found.explanation}${missing}`.trim(), notes: found.errors }]);
        setChosen((c) => c.filter((n) => n !== scenario.name));
      }
    } catch (e) {
      setError(e);
    }
    setNow(null);
    onBusy(false);
  };

  return (
    <div className="rounded-lg border border-accent/40 bg-accent/5 p-3 space-y-3" aria-label="Studio">
      <div className="flex items-center gap-2 text-sm font-medium">
        <Sparkles size={14} className="text-accent" /> Let the studio propose records
        <span className="text-xs text-muted font-normal">They join the top of the list below for you to pick, edit or remove.</span>
      </div>
      {info && !info.can_draft && <ErrorNotice error={info.notice} compact />}
      <RunningInBackground job={job && job.job_id === jobId ? job : null} />
      {info?.can_draft && (
        <>
          <div className="grid sm:grid-cols-2 lg:grid-cols-3 gap-2">
            {info.scenarios.map((s) => (
              <label
                key={s.name}
                className={`flex gap-2 rounded-lg border p-2 cursor-pointer bg-panel ${chosen.includes(s.name) ? "border-accent" : "border-line"}`}
              >
                <input
                  type="checkbox"
                  className="mt-0.5"
                  checked={chosen.includes(s.name)}
                  disabled={!!now}
                  onChange={() => setChosen((c) => (c.includes(s.name) ? c.filter((n) => n !== s.name) : [...c, s.name]))}
                />
                <span>
                  <span className="block text-xs font-medium">{s.label}</span>
                  <span className="block text-xs text-muted">{s.explanation}</span>
                </span>
              </label>
            ))}
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <label className="text-xs text-muted">
              Records of each{" "}
              <select
                value={count}
                disabled={!!now}
                onChange={(e) => setCount(Number(e.target.value))}
                className="rounded-md border border-line bg-bg px-1.5 py-1 text-xs text-ink"
              >
                {Array.from({ length: info.max_count }, (_, i) => (
                  <option key={i} value={i + 1}>
                    {i + 1}
                  </option>
                ))}
              </select>
            </label>
            <input
              value={wish}
              maxLength={2000}
              disabled={!!now}
              onChange={(e) => setWish(e.target.value)}
              aria-label="Wish for the records"
              placeholder="Anything special? For example: only cases with a missing document (optional)"
              className="flex-1 min-w-[14rem] rounded-lg border border-line bg-bg px-3 py-1.5 text-sm"
            />
            {now ? (
              <button
                onClick={() => {
                  stop.current = true;
                  setNow(`${now} (stopping after this one)`);
                }}
                className={btn.secondary}
              >
                Stop
              </button>
            ) : (
              <button onClick={draft} disabled={disabled || !chosen.length || (!sample.length && !dataset)} className={btn.primary}>
                <Sparkles size={14} /> Draft records
              </button>
            )}
          </div>
        </>
      )}
      {now && (
        <div className="text-xs text-muted">
          <Loader2 size={13} className="inline animate-spin mr-1.5" />
          Writing and checking: {now}. Each kind can take a minute or two.
        </div>
      )}
      {said.map((s, i) => (
        <div key={i} className="text-xs">
          <span className="font-medium">{s.label}: </span>
          {s.text}
          {!!s.notes.length && (
            <ul className="list-disc ml-5 text-muted">
              {s.notes.slice(0, 3).map((n) => (
                <li key={n}>{n}</li>
              ))}
            </ul>
          )}
        </div>
      ))}
      <ErrorNotice error={error} compact />
      <div className="text-xs text-muted">
        Records that may hold personal identifiers are not sent to the model. Names and addresses are not detected: check for them.
      </div>
    </div>
  );
}
