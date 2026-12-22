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

export type SharedPer<T> = {
  /** The load for `key`: the same one for every part that asks with that key, a new one when the key changes. */
  get: (key: string) => Promise<T>;
  /** Drops the result (something it shows has changed) and tells every subscriber, so they ask again. */
  changed: () => void;
  /** `listener` runs after each `changed()`; returns the unsubscribe. */
  subscribe: (listener: () => void) => () => void;
  /** Counts the `changed()` calls: a value that tells a hook to ask again. */
  version: () => number;
  /** A part that shows the load holds it while open; when the last one lets go, the result is dropped. */
  hold: () => () => void;
};

// X-66: one load per key, shared by the parts of a page that show it (the left panel's count and Home both read the
// review queue). Only the newest key is kept, so a part asking with a new key (another page) starts a fresh load,
// as each page change did before. A result nobody holds is dropped, so a page opened again (Home, for a person whose
// panel shows no count) loads again too. A failure is forgotten; `changed()` makes everybody ask again.
export function sharedPer<T>(fetcher: () => Promise<T>): SharedPer<T> {
  let key: string | null = null;
  let pending: Promise<T> | null = null;
  let version = 0;
  let holders = 0;
  const listeners = new Set<() => void>();
  return {
    get: (k) => {
      if (k !== key) {
        key = k;
        pending = null;
      }
      if (pending == null) {
        const started = withSignal(undefined, fetcher);
        pending = started;
        started.catch(() => {
          if (pending === started) pending = null;
        });
      }
      return pending;
    },
    changed: () => {
      pending = null;
      version += 1;
      listeners.forEach((l) => l());
    },
    subscribe: (listener) => {
      listeners.add(listener);
      return () => {
        listeners.delete(listener);
      };
    },
    version: () => version,
    hold: () => {
      holders += 1;
      let held = true;
      return () => {
        if (!held) return;
        held = false;
        holders -= 1;
        if (holders === 0) {
          key = null;
          pending = null;
        }
      };
    },
  };
}
