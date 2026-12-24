// A page's own loads, a few at a time and the main ones first (X-109): Home has a dozen cards, and started together
// they wait on each other. Nothing here knows React or the API.
import { startLoad, type LoadResult } from "./abortScope.ts";

/** Lower starts first; loads of one priority start in the order they were asked for. */
export const MAIN = 0;
export const LATER = 1;

type Waiting = { priority: number; order: number; start: () => void };

export function loadQueue(atOnce: number) {
  const waiting: Waiting[] = [];
  let running = 0;
  let asked = 0;
  let scheduled = false;

  const pump = () => {
    scheduled = false;
    while (running < atOnce && waiting.length) {
      waiting.sort((a, b) => a.priority - b.priority || a.order - b.order);
      running += 1;
      waiting.shift()!.start();
    }
  };
  // after the current turn, so that everything a page asks for at once is ordered before anything starts
  const schedule = () => {
    if (scheduled) return;
    scheduled = true;
    queueMicrotask(pump);
  };

  /** Like `startLoad`: returns the cancel. A load cancelled while it waits never starts. */
  return function queued<T>(fetcher: () => Promise<T>, done: (result: LoadResult<T>) => void, priority = LATER): () => void {
    let cancel: (() => void) | null = null;
    let held = false;
    const release = () => {
      if (!held) return;
      held = false;
      running -= 1;
      schedule();
    };
    const entry: Waiting = {
      priority,
      order: asked++,
      start: () => {
        held = true;
        cancel = startLoad(fetcher, (result) => {
          release();
          done(result);
        });
      },
    };
    waiting.push(entry);
    schedule();
    return () => {
      const at = waiting.indexOf(entry);
      if (at >= 0) waiting.splice(at, 1);
      cancel?.(); // aborts the calls and drops their result, so the slot is given back here
      release();
    };
  };
}
