// The model list, fetched once per page load and shared (PF4): the agent chat, the Playground and Home's release
// loop all read it from here. `enabled` false asks for nothing (a page that does not show models yet).
import { useEffect, useState } from "react";
import { api, Model } from "../api";
import { shared } from "./shared.ts";

const models = shared(() => api.models());

export type ModelsState = { data: Model[] | null; error: unknown; loading: boolean };

export function useModels(enabled = true): ModelsState {
  const [state, setState] = useState<ModelsState>(() => {
    const known = models.peek();
    return { data: known ?? null, error: null, loading: enabled && known === undefined };
  });
  useEffect(() => {
    if (!enabled) return;
    let live = true;
    models.get().then(
      (data) => live && setState({ data, error: null, loading: false }),
      (error) => live && setState({ data: null, error, loading: false }),
    );
    return () => {
      live = false;
    };
  }, [enabled]);
  return state;
}
