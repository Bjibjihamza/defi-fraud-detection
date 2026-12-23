import { useCallback } from 'react';
import { useLocation, useSearchParams } from 'react-router-dom';
import type { Location } from 'react-router-dom';

/** Paths that identify a record. Every link to a record is built here. */
export const eventPath = (id: string, revision?: number | null, section?: string) => {
  const query = new URLSearchParams();
  if (revision !== undefined && revision !== null) query.set('revision', String(revision));
  if (section) query.set('section', section);
  return `/investigation/${encodeURIComponent(id)}${query.size ? `?${query}` : ''}`;
};
export const proofPath = (alertId: string) => `/blockchain-audit/proofs/${alertId}`;
export const integrityPath = (alertId: string) => `/blockchain-audit/lab?alert=${alertId}`;
export const explanationPath = (id: string) => `/ml-data-quality/explainability?event=${encodeURIComponent(id)}`;
export const walletGraphPath = (address: string) => `/transaction-network?wallet=${address}&focus=${address}`;
export const eventGraphPath = (id: string) =>
  `/transaction-network?mode=individual&tx=${id.split(':')[1]}&focus=${encodeURIComponent(id)}`;
/** A campaign has many steps, so a transaction or a step selects one of them. */
export const runPath = (run: string, step?: { tx: string } | number) =>
  `/transaction-lab?run=${run}${step === undefined ? '' : typeof step === 'number' ? `&step=${step}` : `&tx=${step.tx}`}`;

export interface Origin { from: string; back?: Origin }
const DEPTH = 8;

export function readOrigin(state: unknown, depth = DEPTH): Origin | undefined {
  const { from, back } = (state ?? {}) as { from?: unknown; back?: unknown };
  // Only a path of this application. "//host" would leave it.
  if (typeof from !== 'string' || !/^\/(?![/\\])/.test(from)) return undefined;
  const previous = depth > 1 ? readOrigin(back, depth - 1) : undefined;
  return previous ? { from, back: previous } : { from };
}

/** State for a link that leaves this page. It keeps the earlier origins, so each page can go back in turn. */
export const here = (location: Location, path = `${location.pathname}${location.search}`): Origin => {
  const back = readOrigin(location.state, DEPTH - 1);
  return back ? { from: path, back } : { from: path };
};

/** URL parameters. A change keeps the way back, which a plain setSearchParams would drop. */
export function useUrlParams(): [URLSearchParams, (update: (next: URLSearchParams) => void, replace?: boolean) => void] {
  const [params, setParams] = useSearchParams();
  const { state } = useLocation();
  return [params, useCallback((update, replace = true) => {
    // The router's updater sees the last rendered URL, so quick changes would undo each other.
    const next = new URLSearchParams(window.location.search);
    update(next);
    setParams(next, { replace, state });
  }, [setParams, state])];
}
