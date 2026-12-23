import type { Candidate, Dataset, Distribution, Level, Point, Scope } from './api';

export const HOME = '/ml-data-quality';
export const CANDIDATES: Record<Candidate, { name: string; color: string; dash?: string; learning: string; training: string }> = {
  random_forest: { name: 'Random Forest', color: '#5f8dfa', learning: 'Supervised', training: 'Labelled normal and anomalous events' },
  global_iforest: { name: 'Global Isolation Forest', color: '#cf7f38', dash: '7 4', learning: 'Unsupervised', training: 'Normal events, all operations together' },
  per_operation_iforest: { name: 'Per-operation Isolation Forests', color: '#1f9e78', dash: '2 3', learning: 'Unsupervised', training: 'Normal events, one forest per operation' },
  statistical_rule: { name: 'Statistical baseline', color: '#b06fd8', dash: '9 3 2 3', learning: 'No learning', training: 'Limits taken from normal events per operation' },
};
export const CANDIDATE_KEYS = Object.keys(CANDIDATES) as Candidate[];
export const LEVELS: Record<Level, string> = { elevated: 'Elevated', critical: 'Critical' };
export const SCOPES: Record<Scope, string> = { ALL: 'All operations', PAYMENT: 'Payments', LOAN_ISSUED: 'Loans issued', LOAN_REPAID: 'Loans repaid' };
export const OPERATIONS = ['PAYMENT', 'LOAN_ISSUED', 'LOAN_REPAID'] as const;
export const NORMAL = '#5f8dfa';
export const ANOMALOUS = '#cf7f38';
export const LIVE_COLOR = '#cf7f38';

export function choose<T extends string>(options: Record<T, unknown>, value: string | null, fallback: T): T {
  return value !== null && Object.hasOwn(options, value) ? value as T : fallback;
}

/** Truncates toward "not quite": 99.996% never reads as 100%. */
export function percent(value: number | null | undefined, digits = 2) {
  if (value === null || value === undefined) return 'Not defined';
  const scale = 10 ** digits;
  let shown = Math.round(value * 100 * scale) / scale;
  if (value < 1 && shown >= 100) shown = 100 - 1 / scale;
  if (value > 0 && shown <= 0) return `< ${(1 / scale).toFixed(digits)}%`;
  return `${shown.toFixed(digits)}%`;
}
export const ratio = (value: number | null | undefined, digits = 3) => value === null || value === undefined ? 'Not defined' : value.toFixed(digits);

export function rates([, tn, fp, fn, tp]: Point) {
  const part = (top: number, bottom: number) => bottom ? top / bottom : null;
  return {
    precision: part(tp, tp + fp), recall: part(tp, tp + fn), falsePositiveRate: part(fp, fp + tn),
    f1: part(2 * tp, 2 * tp + fp + fn), flagged: tp + fp, total: tn + fp + fn + tp,
  };
}

/** Recall against precision, strictest threshold first. Average precision is the area of the steps. */
export function precisionRecall(points: Point[]): [number, number][] {
  const line = [...points].reverse().map((point) => {
    const { recall, precision } = rates(point);
    return [recall ?? 0, precision ?? 0] as [number, number];
  });
  return line.length ? [[0, line[0][1]], ...line] : [];
}
export function roc(points: Point[]): [number, number][] {
  return [[0, 0], ...[...points].reverse().map((point) => {
    const { recall, falsePositiveRate } = rates(point);
    return [falsePositiveRate ?? 0, recall ?? 0] as [number, number];
  })];
}
export const pointAt = (sweep: Point[], threshold: number) =>
  sweep.reduce((best, point) => Math.abs(point[0] - threshold) < Math.abs(best[0] - threshold) ? point : best, sweep[0]);

const compact = new Intl.NumberFormat('en-US', { maximumSignificantDigits: 3 });
export const short = (value: number) => value >= 10_000 ? `${compact.format(value / 1000)}k` : compact.format(value);
export const present = ({ count, missing }: Distribution) => count - missing;
export const prevalence = (item: Pick<Dataset, 'events' | 'anomalous'>) => item.events ? item.anomalous / item.events : null;

export type State = 'passed' | 'exceptions' | 'empty';
export const checkState = ({ passed, total }: { passed: number; total: number }): State =>
  total === 0 ? 'empty' : passed === total ? 'passed' : 'exceptions';

const all = 'All operations';
/** Facts about the inputs that the definitions in the Investigation Center do not cover. */
export const FEATURE_FACTS: Record<string, { type: string; unit: string; missing: string; applies: string }> = {
  amount: { type: 'Number', unit: 'DUSD', missing: 'Never missing', applies: all },
  avg_amount: { type: 'Number', unit: 'DUSD', missing: 'No earlier operation of this type. Training median and missing indicator', applies: all },
  amount_ratio: { type: 'Number', unit: 'ratio', missing: 'No earlier operation of this type. Training median and missing indicator', applies: all },
  tx_count_1min: { type: 'Integer', unit: 'operations', missing: 'Never missing', applies: all },
  tx_count_1h: { type: 'Integer', unit: 'operations', missing: 'Never missing', applies: all },
  time_since_last_tx: { type: 'Number', unit: 'seconds of block time', missing: 'First operation of the wallet. Training median, without an indicator because no training event lacked it', applies: all },
  unique_recipients: { type: 'Integer', unit: 'recipients', missing: 'Never missing', applies: `${all}, counts earlier payments` },
  new_recipient: { type: 'Yes or no', unit: 'None', missing: 'Never missing', applies: 'Payments. Always “No” for loan operations' },
  active_loans: { type: 'Integer', unit: 'loans', missing: 'Never missing', applies: all },
  operation_type: { type: 'Category', unit: 'code 0, 1 or 2', missing: 'Never missing', applies: `${all}, one-hot encoded` },
  history_missing: { type: 'Yes or no', unit: 'None', missing: 'Never missing', applies: all },
};
/** Every input with a distribution. The operation type is shown as counts instead. */
export const PLOTTED = Object.keys(FEATURE_FACTS).filter((key) => key !== 'operation_type');
