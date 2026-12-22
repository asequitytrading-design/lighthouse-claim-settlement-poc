// React side of the poller (PF2): one poller for the component's lifetime, reading the latest `run` and `delay`.
import { useCallback, useEffect, useRef, useState } from "react";
import { createPoller, NOTICE_AFTER_FAILURES, type Poller } from "./poller";

export type Polling = {
  /** Poll now (manual refresh, after a start or cancel). */
  now: () => void;
  /** Re-read `delay()`: call when what it depends on changed. */
  update: () => void;
  /** The last error once polling failed NOTICE_AFTER_FAILURES times in a row; null again after a success. */
  error: unknown;
};

export function usePolling(run: () => Promise<unknown>, delay: () => number | null, { immediate = false } = {}): Polling {
  const runRef = useRef(run);
  const delayRef = useRef(delay);
  useEffect(() => {
    runRef.current = run;
    delayRef.current = delay;
  });
  const [error, setError] = useState<unknown>(null);
  const poller = useRef<Poller | null>(null);
  useEffect(() => {
    const p = createPoller({
      run: () => runRef.current(),
      delay: () => delayRef.current(),
      onFailure: (failures, e) => {
        if (failures >= NOTICE_AFTER_FAILURES) setError(e);
      },
      onSuccess: () => setError(null),
    });
    poller.current = p;
    p.start();
    if (immediate) p.now();
    return () => {
      p.stop();
      poller.current = null;
    };
  }, [immediate]);
  const now = useCallback(() => poller.current?.now(), []);
  const update = useCallback(() => poller.current?.update(), []);
  return { now, update, error };
}
