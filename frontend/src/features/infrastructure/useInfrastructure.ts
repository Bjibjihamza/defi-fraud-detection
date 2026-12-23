import { useCallback, useEffect, useRef, useState } from 'react';
import { infrastructureApi } from './api';
import type { Status, Topology } from './api';
import { MAX_CHANGES, compareStatus } from './model';
import type { Change } from './model';

export const REFRESH_SECONDS = 5;
export const STALE_SECONDS = 20;

interface State { status?: Status; error?: string; updatedAt?: number; changes: Change[]; latest: Change[] }

/** One poll for the whole workspace. The next request starts only after the previous one ends. */
export function useStatus(paused: boolean) {
  const [state, setState] = useState<State>({ changes: [], latest: [] });
  const [fetching, setFetching] = useState(false);
  const [manual, setManual] = useState(0);
  const [stale, setStale] = useState(false);
  const done = useRef(-1);

  useEffect(() => {
    if (paused && done.current === manual) return;
    const controller = new AbortController();
    let timer: number | undefined;
    const later = () => { if (!paused && !document.hidden) timer = window.setTimeout(poll, REFRESH_SECONDS * 1000); };

    async function poll() {
      window.clearTimeout(timer);
      setFetching(true);
      try {
        const status = await infrastructureApi.status(controller.signal);
        if (controller.signal.aborted) return;
        done.current = manual;
        const at = Date.now();
        setState((previous) => {
          const found = previous.status ? compareStatus(previous.status, status, at) : [];
          return {
            status, updatedAt: at, latest: found.length ? found : previous.latest,
            changes: found.length ? [...found.reverse(), ...previous.changes].slice(0, MAX_CHANGES) : previous.changes,
          };
        });
      } catch (problem) {
        if (controller.signal.aborted) return;
        done.current = manual;
        setState((previous) => ({ ...previous, error: problem instanceof Error ? problem.message : 'The infrastructure status could not be loaded.' }));
      }
      setFetching(false);
      later();
    }
    // A hidden tab stops asking. It asks once when it becomes visible again.
    const visible = () => { if (document.hidden) window.clearTimeout(timer); else if (!paused) { window.clearTimeout(timer); timer = window.setTimeout(poll, 0); } };
    document.addEventListener('visibilitychange', visible);
    void poll();
    return () => { controller.abort(); window.clearTimeout(timer); document.removeEventListener('visibilitychange', visible); };
  }, [paused, manual]);

  const { updatedAt } = state;
  useEffect(() => {
    if (!updatedAt) return;
    setStale(false);
    const timer = window.setTimeout(() => setStale(true), Math.max(0, updatedAt + STALE_SECONDS * 1000 - Date.now()));
    return () => window.clearTimeout(timer);
  }, [updatedAt]);
  const refresh = useCallback(() => setManual((count) => count + 1), []);
  return { ...state, fetching, stale, refresh };
}

/** The topology changes only with a deployment, so it is loaded once and retried until it arrives. */
export function useTopology() {
  const [topology, setTopology] = useState<Topology>();
  const [error, setError] = useState('');
  useEffect(() => {
    const controller = new AbortController();
    let timer: number;
    const load = () => infrastructureApi.topology(controller.signal).then(
      (value) => { setTopology(value); setError(''); },
      (problem: unknown) => {
        if (controller.signal.aborted) return;
        setError(problem instanceof Error ? problem.message : 'The topology could not be loaded.');
        timer = window.setTimeout(load, REFRESH_SECONDS * 1000);
      });
    void load();
    return () => { controller.abort(); window.clearTimeout(timer); };
  }, []);
  return { topology, error };
}
