import type { Alert, Health, Metrics, Page, Proof, Transaction } from './types';

export interface Resource<T> {
  data?: T;
  error?: string;
}

export class ApiError extends Error {
  constructor(message: string) {
    super(message);
    this.name = 'ApiError';
  }
}

export async function get<T extends { schema_version: 1 }>(
  path: string,
  signal: AbortSignal,
  allowDegradedHealth = false,
  init: RequestInit = {},
): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`/api/${path}`, {
      ...init,
      headers: new Headers(init.headers ?? { Accept: 'application/json' }),
      cache: 'no-store',
      signal: AbortSignal.any([signal, AbortSignal.timeout(10_000)]),
    });
  } catch {
    throw new ApiError('The monitoring API could not be reached.');
  }

  const isDegradedHealth = allowDegradedHealth && response.status === 503;
  const body: unknown = await response.json().catch(() => null);
  if (!response.ok && !isDegradedHealth) {
    const detail = typeof body === 'object' && body !== null && 'detail' in body ? body.detail : null;
    const message = Array.isArray(detail) ? detail[0]?.msg : detail;
    throw new ApiError(typeof message === 'string' ? message : `The monitoring API returned HTTP ${response.status}.`);
  }
  if (
    typeof body !== 'object' ||
    body === null ||
    !('schema_version' in body) ||
    body.schema_version !== 1 ||
    (isDegradedHealth && (!('status' in body) || body.status !== 'DEGRADED'))
  ) {
    throw new ApiError('The monitoring API returned an unsupported response.');
  }
  return body as T;
}

export const monitoringApi = {
  metrics: (signal: AbortSignal) => get<Metrics>('metrics', signal),
  health: (signal: AbortSignal) => get<Health>('health', signal, true),
  transactions: (signal: AbortSignal) =>
    get<Page<Transaction>>('transactions?scope=canonical&limit=6', signal),
  alerts: (signal: AbortSignal) => get<Page<Alert>>('alerts?status=active&limit=6', signal),
  proofs: (signal: AbortSignal) =>
    get<Page<Proof>>('proofs?scope=canonical&status=CONFIRMED&limit=4', signal),
};
