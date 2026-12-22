export const ranges = {
  all: 'All available history', '15m': 'Last 15 minutes', '1h': 'Last hour',
  '24h': 'Last 24 hours', '7d': 'Last 7 days', custom: 'Custom range (UTC)',
} as const;
/** Newest matching operations requested from the API. Sent explicitly so the page can state it. */
export const LOADED_EVENTS = 500;
export type Range = keyof typeof ranges;
const seconds: Partial<Record<Range, number>> = { '15m': 900, '1h': 3600, '24h': 86_400, '7d': 604_800 };

export const FILTER_KEYS = ['range', 'start', 'end', 'operation', 'severity', 'wallet', 'tx', 'min', 'max', 'run'];
export const patterns: Record<string, { test: RegExp; hint: string }> = {
  wallet: { test: /^[A-Za-z0-9-]{1,42}$/, hint: 'Use a wallet label, a full address or its first characters.' },
  tx: { test: /^0x[0-9a-fA-F]{1,64}$/, hint: 'Start with 0x followed by hexadecimal characters.' },
  min: { test: /^(0|[1-9][0-9]{0,77})(\.[0-9]{1,18})?$/, hint: 'Use a plain decimal amount.' },
  score: { test: /^(100(\.0+)?|[0-9]{1,2}(\.[0-9]{1,4})?)$/, hint: 'Use a score from 0 to 100.' },
  max: { test: /^(0|[1-9][0-9]{0,77})(\.[0-9]{1,18})?$/, hint: 'Use a plain decimal amount.' },
};

/** Page URL parameters to API query. All filtering happens in one place, on the server. */
export function toQuery(params: URLSearchParams) {
  const query = new URLSearchParams({ limit: String(LOADED_EVENTS) });
  const range = params.get('range') as Range | null;
  const window = range && seconds[range];
  if (window) query.set('window_seconds', String(window));
  if (range === 'custom') {
    for (const key of ['start', 'end']) {
      const value = params.get(key);
      if (value && !Number.isNaN(Date.parse(`${value}Z`))) query.set(key, new Date(`${value}Z`).toISOString());
    }
  }
  for (const key of ['operation', 'severity']) params.getAll(key).forEach((value) => query.append(key, value));
  for (const [key, name] of [['wallet', 'wallet'], ['tx', 'tx_hash'], ['min', 'min_amount'], ['max', 'max_amount']]) {
    const value = params.get(key);
    if (value && patterns[key].test.test(value)) query.set(name, value);
  }
  const run = params.get('run');
  if (run) query.set('run_id', run);
  return query.toString();
}
