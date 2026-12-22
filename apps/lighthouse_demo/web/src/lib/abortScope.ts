// Cancelling a page's own calls (PF4). `withSignal(signal, call)` makes every API call that `call` starts
// synchronously carry `signal` (`json()` in api.ts reads `scopedSignal()` before its first await), so a card can be
// cancelled without each API function taking a signal. `startLoad` runs one load and returns its cancel: the
// calls are aborted and the result is dropped. Nothing here knows React or the API.

let current: AbortSignal | undefined;

/** Runs `call` with `signal` as the scope's signal; `undefined` runs it outside any scope (a shared load). */
export function withSignal<T>(signal: AbortSignal | undefined, call: () => T): T {
  const previous = current;
  current = signal;
  try {
    return call();
  } finally {
    current = previous;
  }
}

/** The signal of the scope a call is started in, if any. */
export const scopedSignal = (): AbortSignal | undefined => current;

export type LoadResult<T> = { data: T | null; error: unknown };

/** Starts `fetcher` in its own scope; `done` gets the result unless the returned cancel ran first. */
export function startLoad<T>(fetcher: () => Promise<T>, done: (result: LoadResult<T>) => void): () => void {
  const controller = new AbortController();
  let live = true;
  let pending: Promise<T>;
  try {
    pending = withSignal(controller.signal, fetcher);
  } catch (error) {
    pending = Promise.reject(error);
  }
  pending.then(
    (data) => {
      if (live) done({ data, error: null });
    },
    (error) => {
      if (live) done({ data: null, error });
    },
  );
  return () => {
    live = false;
    controller.abort();
  };
}
