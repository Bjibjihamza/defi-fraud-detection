import type { Operation } from '../api/types';

export const operationLabels: Record<Operation, string> = {
  PAYMENT: 'Payment',
  LOAN_ISSUED: 'Loan issued',
  LOAN_REPAID: 'Loan repaid',
};

const integer = new Intl.NumberFormat('en-US');
const dateTime = new Intl.DateTimeFormat('en-GB', {
  timeZone: 'UTC', day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit',
});
const clock = new Intl.DateTimeFormat('en-GB', {
  timeZone: 'UTC', hour: '2-digit', minute: '2-digit', second: '2-digit',
});
const decimals = new Intl.NumberFormat('en-US', {
  minimumFractionDigits: 1, maximumFractionDigits: 1,
});

export function formatCount(value: number | null | undefined) {
  return value === null || value === undefined ? '—' : integer.format(value);
}

/** Rounds down, so 98.97 never reads as 99.0 beside an elevated badge. */
export function formatScore(value: number) {
  const tenths = Math.round(value * 10);
  return decimals.format((tenths / 10 > value ? tenths - 1 : tenths) / 10);
}

export function formatUtc(value: string | null) {
  return value ? dateTime.format(new Date(value)) : '—';
}

export function formatClock(value: number) {
  return clock.format(new Date(value));
}

export function formatAmount(raw: string, scale: number) {
  const padded = raw.padStart(scale + 1, '0');
  const boundary = padded.length - scale;
  const whole = integer.format(BigInt(padded.slice(0, boundary)));
  const fraction = padded.slice(boundary).replace(/0+$/, '');
  return fraction ? `${whole}.${fraction}` : whole;
}

export function shortHex(value: string) {
  return value.length > 16 ? `${value.slice(0, 8)}…${value.slice(-5)}` : value;
}

export function exactTime(date: string) {
  return new Date(date).toISOString().replace('T', ' ').replace(/(\.000)?Z$/, ' UTC');
}

export function formatDuration(milliseconds: number) {
  if (milliseconds < 1) return 'under 1 ms';
  return milliseconds < 1000 ? `${Math.round(milliseconds)} ms` : `${(milliseconds / 1000).toFixed(2)} s`;
}
