// Loading a page's code on first open (PF6). A chunk can fail to arrive: a network blip, or a redeploy that replaced
// the hashed files the open page still names. It is tried once more (browsers that fetch a failed module again recover
// from a blip; Chrome keeps the failure, checked 2026-12-22), and then reported as a `PageLoadFailed`, so the page
// boundary offers a reload of the app, which recovers in every case, instead of drawing the page again.

export class PageLoadFailed extends Error {
  readonly cause: unknown; // the last import error (ES2020 has no Error options)
  constructor(cause: unknown) {
    super("the page's code could not be loaded");
    this.name = "PageLoadFailed";
    this.cause = cause;
  }
}

/** `importer()`, tried once more after `wait` ms when it fails; then a `PageLoadFailed` carrying the last error. */
export async function retryImport<T>(
  importer: () => Promise<T>,
  { retries = 1, wait = 400, sleep = (ms: number) => new Promise<void>((r) => setTimeout(r, ms)) } = {},
): Promise<T> {
  let last: unknown;
  for (let attempt = 0; attempt <= retries; attempt++) {
    if (attempt > 0) await sleep(wait);
    try {
      return await importer();
    } catch (error) {
      last = error;
    }
  }
  throw new PageLoadFailed(last);
}
