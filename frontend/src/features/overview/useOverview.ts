import { useEffect, useState } from 'react';
import type { Resource } from '../../api/client';
import { ApiError, monitoringApi } from '../../api/client';
import type { Alert, Health, Metrics, Page, Proof, Transaction } from '../../api/types';

export const REFRESH_SECONDS = 10;

interface Overview {
  metrics: Resource<Metrics>;
  health: Resource<Health>;
  transactions: Resource<Page<Transaction>>;
  alerts: Resource<Page<Alert>>;
  proofs: Resource<Page<Proof>>;
  checkedAt?: number;
}

async function capture<T>(request: Promise<T>): Promise<Resource<T>> {
  try {
    return { data: await request };
  } catch (error) {
    return {
      error: error instanceof ApiError ? error.message : 'The monitoring data could not be loaded.',
    };
  }
}

function retainStale<T>(previous: Resource<T>, next: Resource<T>): Resource<T> {
  return next.error ? { data: previous.data, error: next.error } : next;
}

export function useOverview() {
  const [overview, setOverview] = useState<Overview>({
    metrics: {}, health: {}, transactions: {}, alerts: {}, proofs: {},
  });
  const [refreshing, setRefreshing] = useState(true);
  const [refreshCount, setRefreshCount] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    let timer: number | undefined;

    async function poll() {
      setRefreshing(true);
      const [metrics, health, transactions, alerts, proofs] = await Promise.all([
        capture(monitoringApi.metrics(signal)),
        capture(monitoringApi.health(signal)),
        capture(monitoringApi.transactions(signal)),
        capture(monitoringApi.alerts(signal)),
        capture(monitoringApi.proofs(signal)),
      ]);
      if (signal.aborted) return;
      const checkedAt = Date.now();
      setOverview((previous) => ({
        metrics: retainStale(previous.metrics, metrics),
        health: retainStale(previous.health, health),
        transactions: retainStale(previous.transactions, transactions),
        alerts: retainStale(previous.alerts, alerts),
        proofs: retainStale(previous.proofs, proofs),
        checkedAt,
      }));
      setRefreshing(false);
      timer = window.setTimeout(poll, REFRESH_SECONDS * 1000);
    }

    void poll();
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [refreshCount]);

  return {
    overview,
    refreshing,
    refresh: () => setRefreshCount((count) => count + 1),
  };
}
