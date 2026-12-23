import { patterns } from '../network/filters.ts';

/** Pure helpers: URL to API query, and the meaning of the 11 stored model inputs. */

export const PAGE_SIZE = 25;
export type View = 'transactions' | 'alerts';
export const SORTS = {
  time: 'Block time', detected: 'Detection time', amount: 'Amount', score: 'Risk score', operation: 'Operation',
} as const;
export type Sort = keyof typeof SORTS;
export const AUDIT = {
  CONFIRMED: 'Anchor confirmed', PENDING: 'Anchor pending', SUBMITTED: 'Anchor submitted', FAILED: 'Anchor failed',
  ANCHOR_ORPHANED: 'Anchor orphaned', NONE: 'No proof',
} as const;
export type AuditStatus = keyof typeof AUDIT;
export const FILTER_KEYS = [
  'start', 'end', 'operation', 'severity', 'wallet', 'tx', 'min', 'max', 'minscore', 'maxscore', 'audit', 'run', 'scope',
];

export const viewOf = (params: URLSearchParams): View => params.get('view') === 'alerts' ? 'alerts' : 'transactions';

export function sortOf(params: URLSearchParams): { sort: Sort; direction: 'asc' | 'desc' } {
  const wanted = params.get('sort');
  return {
    sort: wanted && Object.hasOwn(SORTS, wanted) ? wanted as Sort : viewOf(params) === 'alerts' ? 'detected' : 'time',
    direction: params.get('dir') === 'asc' ? 'asc' : 'desc',
  };
}

export const pageOf = (params: URLSearchParams) => Math.min(4000, Math.max(1, Number.parseInt(params.get('page') ?? '1', 10) || 1));

export function toQuery(params: URLSearchParams) {
  const { sort, direction } = sortOf(params);
  const query = new URLSearchParams({
    limit: String(PAGE_SIZE), offset: String((pageOf(params) - 1) * PAGE_SIZE), sort, direction,
  });
  if (viewOf(params) === 'alerts') query.set('alerts_only', 'true');
  for (const key of ['start', 'end']) {
    const value = params.get(key);
    if (value && !Number.isNaN(Date.parse(`${value}Z`))) query.set(key, new Date(`${value}Z`).toISOString());
  }
  for (const [key, name] of [['operation', 'operation'], ['severity', 'severity'], ['audit', 'audit_status']]) {
    params.getAll(key).forEach((value) => query.append(name, value));
  }
  for (const [key, name, pattern] of [
    ['wallet', 'wallet', 'wallet'], ['tx', 'tx_hash', 'tx'], ['min', 'min_amount', 'min'], ['max', 'max_amount', 'max'],
    ['minscore', 'min_score', 'score'], ['maxscore', 'max_score', 'score'],
  ]) {
    const value = params.get(key);
    if (value && patterns[pattern].test.test(value)) query.set(name, value);
  }
  for (const [key, name] of [['run', 'run_id'], ['scope', 'scope']]) {
    const value = params.get(key);
    if (value) query.set(name, value);
  }
  return query.toString();
}

export type FeatureValue = number | boolean | null;
export interface FeatureDefinition {
  key: string; label: string; meaning: string; format: (value: number | boolean) => string; missing?: string;
}

const number = new Intl.NumberFormat('en-US', { maximumFractionDigits: 6 });
const dusd = (value: number | boolean) => `${number.format(Number(value))} DUSD`;
export const OPERATION_NOUNS = { PAYMENT: 'payment', LOAN_ISSUED: 'loan issuance', LOAN_REPAID: 'repayment' } as const;
export const count = (unit: string) => (value: number | boolean) => `${number.format(Number(value))} ${unit}${value === 1 ? '' : 's'}`;
const yesNo = (value: number | boolean) => value ? 'Yes' : 'No';

export function formatSeconds(total: number) {
  if (total < 60) return `${number.format(total)} s`;
  const parts = [[86_400, 'd'], [3600, 'h'], [60, 'min'], [1, 's']] as const;
  let rest = Math.floor(total);
  const text = parts.flatMap(([size, unit]) => {
    const amount = Math.floor(rest / size);
    rest -= amount * size;
    return amount ? [`${amount} ${unit}`] : [];
  }).slice(0, 2).join(' ');
  return `${text} (${number.format(total)} s)`;
}

const OPERATION_CODES = ['Payment', 'Loan issued', 'Loan repaid'];
const noAverage = 'Not available. The wallet had no earlier operation of this type.';

/** Meanings follow processing/feature_engineering.py. Every value excludes the event itself. */
export const FEATURE_GROUPS: { title: string; features: FeatureDefinition[] }[] = [
  { title: 'Transaction characteristics', features: [
    { key: 'amount', label: 'Amount', format: dusd, meaning: 'Token amount of this operation.' },
  ] },
  { title: 'Historical wallet behavior', features: [
    { key: 'avg_amount', label: 'Average earlier amount', format: dusd, missing: noAverage,
      meaning: 'Mean amount of the wallet’s earlier operations of the same type.' },
    { key: 'amount_ratio', label: 'Amount relative to average', format: (value) => `${number.format(Number(value))} ×`,
      missing: noAverage, meaning: 'Amount divided by that average.' },
  ] },
  { title: 'Transaction frequency', features: [
    { key: 'tx_count_1min', label: 'Operations in the last minute', format: count('operation'),
      meaning: 'Earlier operations by the wallet within 60 seconds of block time.' },
    { key: 'tx_count_1h', label: 'Operations in the last hour', format: count('operation'),
      meaning: 'Earlier operations by the wallet within one hour of block time.' },
    { key: 'time_since_last_tx', label: 'Time since previous operation', format: (value) => formatSeconds(Number(value)),
      missing: 'Not available. This was the wallet’s first operation.',
      meaning: 'Block time elapsed since the wallet’s previous operation.' },
  ] },
  { title: 'Recipient relationships', features: [
    { key: 'unique_recipients', label: 'Recipients in the last hour', format: count('recipient'),
      meaning: 'Different payment recipients used by the wallet in the last hour.' },
    { key: 'new_recipient', label: 'First payment to this recipient', format: yesNo,
      meaning: 'Whether the wallet had never paid this recipient before. Always “No” for loan operations.' },
  ] },
  { title: 'Loan activity', features: [
    { key: 'active_loans', label: 'Active loans before the event', format: count('loan'),
      meaning: 'Loans of the wallet with outstanding debt just before this operation.' },
  ] },
  { title: 'Operation and history context', features: [
    { key: 'operation_type', label: 'Operation type', format: (value) => `${OPERATION_CODES[Number(value)] ?? 'Unknown'} (code ${Number(value)})`,
      meaning: 'Selects the calibration set for the score.' },
    { key: 'history_missing', label: 'Same-type history missing', format: yesNo,
      meaning: 'Whether the wallet had no earlier operation of this type.' },
  ] },
];
export const FEATURE_COUNT = FEATURE_GROUPS.reduce((total, { features }) => total + features.length, 0);

export type FeatureStatus = 'available' | 'missing' | 'absent';
export function readFeature(features: Record<string, FeatureValue> | null, { key, format, missing }: FeatureDefinition):
  { status: FeatureStatus; text: string } {
  if (!features || !(key in features)) return { status: 'absent', text: 'Not recorded' };
  const value = features[key];
  if (value === null) return { status: 'missing', text: missing ?? 'Not available' };
  return { status: 'available', text: format(value) };
}

export const positionOnScale = (score: number, low = 0, high = 100) =>
  Math.min(100, Math.max(0, (score - low) / (high - low) * 100));
