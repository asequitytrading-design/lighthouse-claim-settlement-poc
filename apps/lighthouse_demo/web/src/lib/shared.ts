// One load shared by every part of the page that needs it (PF4: the model list is fetched once per page load).
// The first `get()` starts it, later ones get the same promise; a failure is forgotten, so the next `get()` asks
// again. It runs outside any cancellable scope: one part leaving must not cancel what another still waits for.
import { withSignal } from "./abortScope.ts";

export type Shared<T> = {
  get: () => Promise<T>;
  /** The value once it arrived (undefined before, and after a failure). */
  peek: () => T | undefined;
};

export function shared<T>(fetcher: () => Promise<T>): Shared<T> {
  let pending: Promise<T> | null = null;
  let value: T | undefined;
  return {
    get: () => {
      if (pending == null) {
        const started = withSignal(undefined, fetcher);
        pending = started;
        started.then(
          (v) => {
            value = v;
          },
          () => {
            if (pending === started) pending = null;
          },
        );
      }
      return pending;
    },
    peek: () => value,
  };
}
