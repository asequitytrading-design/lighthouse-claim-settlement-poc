// The review queue, loaded once for the page being shown (X-66): the left panel's waiting count, Home and the Review &
// publish page all read it from here, so a Home load asks `/api/review/queue` once instead of twice. A page change
// (or another organization) asks again, as the panel did before, and so does a page opened again once nothing showed
// the queue in between; a decision or publish (`reviewQueueChanged`) makes every part that shows it ask again at once.
import { useEffect, useState, useSyncExternalStore } from "react";
import { api, ReviewQueue } from "../api";
import { sharedPer } from "./shared.ts";

const queue = sharedPer(() => api.reviewQueue());

/** Something the queue shows changed (a decision, a publish, a refresh): everybody showing it asks again. */
export const reviewQueueChanged = () => queue.changed();

export type QueueState = { data: ReviewQueue | null; error: unknown; loading: boolean };

/** The queue for the page `view` of organization `org`; `enabled` false asks for nothing. */
export function useReviewQueue(view: string, org: string | null | undefined, enabled = true): QueueState {
  const version = useSyncExternalStore(queue.subscribe, queue.version);
  const [state, setState] = useState<QueueState>({ data: null, error: null, loading: enabled });
  useEffect(() => {
    if (!enabled) {
      setState({ data: null, error: null, loading: false });
      return;
    }
    let live = true;
    const release = queue.hold(); // held while shown, so a page opened again later loads again
    setState((s) => ({ ...s, error: null, loading: true }));
    queue.get(`${view}|${org ?? ""}`).then(
      (data) => live && setState({ data, error: null, loading: false }),
      (error) => live && setState({ data: null, error, loading: false }),
    );
    return () => {
      live = false;
      release();
    };
  }, [view, org, enabled, version]);
  return state;
}
