import { PAGE_SIZE, pageOf } from '../investigation/model.ts';
import { patterns } from '../network/filters.ts';

export const SORTS = {
  requested: 'Request time', confirmed: 'Confirmation time', operation: 'Operation', score: 'Risk score', block: 'Anchor block', gas: 'Gas used',
} as const;
export type Sort = keyof typeof SORTS;
export const FILTERS = ['alert', 'tx', 'anchor', 'digest', 'start', 'end', 'state', 'scope', 'operation'];

export function sortOf(params: URLSearchParams): { sort: Sort; direction: 'asc' | 'desc' } {
  const wanted = params.get('sort');
  return {
    sort: wanted && Object.hasOwn(SORTS, wanted) ? wanted as Sort : 'confirmed',
    direction: params.get('dir') === 'asc' ? 'asc' : 'desc',
  };
}

export function toQuery(params: URLSearchParams) {
  const query = new URLSearchParams({
    limit: String(PAGE_SIZE), offset: String((pageOf(params) - 1) * PAGE_SIZE), ...sortOf(params),
  });
  for (const [key, name] of [['alert', 'alert_id'], ['tx', 'tx_hash'], ['anchor', 'anchor_tx_hash'], ['digest', 'digest']]) {
    const value = params.get(key);
    if (value && patterns.tx.test.test(value)) query.set(name, value);
  }
  for (const key of ['start', 'end']) {
    const value = params.get(key);
    if (value && !Number.isNaN(Date.parse(`${value}Z`))) query.set(key, new Date(`${value}Z`).toISOString());
  }
  for (const key of ['state', 'scope']) {
    const value = params.get(key);
    if (value) query.set(key, value);
  }
  params.getAll('operation').forEach((value) => query.append('operation', value));
  return query.toString();
}
