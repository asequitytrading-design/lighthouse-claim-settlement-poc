// Pages that load their code when first opened (PF6): the first load carries the shell and Home only. While a page's
// code arrives, a loading state shows; if it cannot arrive (lib/lazyRetry.ts tries once more), PageBoundary offers a
// reload of the app.
import { ComponentType, lazy, LazyExoticComponent } from "react";
import { Loader2 } from "lucide-react";
import { retryImport } from "../lib/lazyRetry";

export function lazyPage<P extends object>(importer: () => Promise<{ default: ComponentType<P> }>): LazyExoticComponent<ComponentType<P>> {
  return lazy(() => retryImport(importer));
}

/** A named export as a lazy component (the modules that hold several pages). */
export function lazyNamed<M, P extends object>(
  importer: () => Promise<M>,
  pick: (module: M) => ComponentType<P>,
): LazyExoticComponent<ComponentType<P>> {
  return lazy(() => retryImport(importer).then((m) => ({ default: pick(m) })));
}

/** What shows while a page's code loads: announced once, never a blank page. */
export function PageLoading({ label = "Loading page" }: { label?: string }) {
  return (
    <div role="status" aria-live="polite" className="flex-1 grid place-items-center p-6 text-muted">
      <span className="inline-flex items-center gap-2 text-sm">
        <Loader2 size={16} className="animate-spin" aria-hidden /> {label}
      </span>
    </div>
  );
}
