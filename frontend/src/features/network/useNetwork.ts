import { useEffect, useRef, useState } from 'react';
import { readNetwork } from './api';
import type { Snapshot } from './api';
import { compare, uniqueEvents } from './model';
import type { Changes } from './model';

export const REFRESH_SECONDS = 5;

interface State {
  query?: string;
  snapshot?: Snapshot;
  error?: string;
  updatedAt?: number;
  /** Latest difference between two backend snapshots of the same query. */
  changes?: Changes & { at: number };
}

const isChange = ({ added, replaced, scored, proofs, left }: Changes) =>
  added.length + replaced + scored + proofs + left > 0;

export function useNetwork(query: string, paused: boolean) {
  const [state, setState] = useState<State>({});
  const [fetching, setFetching] = useState(false);
  const [manual, setManual] = useState(0);
  const loaded = useRef('');
  const request = `${manual}|${query}`;

  useEffect(() => {
    // Pausing stops the timer. A changed filter or a manual refresh still loads once.
    if (paused && loaded.current === request) return;
    const controller = new AbortController();
    let timer: number | undefined;

    // The next request is scheduled after the previous one ends, so requests never overlap.
    async function poll() {
      setFetching(true);
      try {
        const result = await readNetwork(query, controller.signal);
        if (controller.signal.aborted) return;
        loaded.current = request;
        const at = Date.now();
        const snapshot = { ...result, events: uniqueEvents(result.events) };
        setState((previous) => {
          if (previous.query !== query || !previous.snapshot) return { query, snapshot, updatedAt: at };
          const changes = compare(previous.snapshot, snapshot);
          const same = !isChange(changes) && JSON.stringify(previous.snapshot) === JSON.stringify(snapshot);
          return {
            query, updatedAt: at,
            // Keep the object identity of an unchanged snapshot, so the graph does no work.
            snapshot: same ? previous.snapshot : snapshot,
            changes: isChange(changes) ? { ...changes, at } : previous.changes,
          };
        });
      } catch (problem) {
        if (controller.signal.aborted) return;
        const error = problem instanceof Error ? problem.message : 'The network data could not be loaded.';
        setState((previous) => ({ ...previous, error }));
      }
      setFetching(false);
      if (!paused) timer = window.setTimeout(poll, REFRESH_SECONDS * 1000);
    }

    void poll();
    return () => { controller.abort(); window.clearTimeout(timer); };
  }, [query, paused, request]);

  return {
    ...state, fetching,
    /** The visible snapshot still belongs to the previous filters. */
    outdated: state.snapshot !== undefined && state.query !== query,
    refresh: () => setManual((count) => count + 1),
  };
}
