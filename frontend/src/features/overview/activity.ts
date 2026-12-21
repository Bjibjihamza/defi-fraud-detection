import { utcHour } from 'd3';
import type { ActivityBucket, Operation } from '../../api/types';

export type WindowHours = 24 | 48;
export type IndexedHour = { time: number } & Record<Operation, number>;

export function activityWindow(buckets: ActivityBucket[], hours: WindowHours): IndexedHour[] {
  if (!buckets.length) return [];

  const first = Math.min(...buckets.map(({ hour }) => Date.parse(hour)));
  const last = Math.max(...buckets.map(({ hour }) => Date.parse(hour)));
  const start = Math.max(first, +utcHour.offset(new Date(last), -(hours - 1)));
  const data = new Map(
    utcHour.range(new Date(start), utcHour.offset(new Date(last), 1)).map((time) => [
      +time, { time: +time, PAYMENT: 0, LOAN_ISSUED: 0, LOAN_REPAID: 0 },
    ]),
  );
  for (const { hour, operation, count } of buckets) {
    const row = data.get(Date.parse(hour));
    if (row) row[operation] += count;
  }
  return [...data.values()];
}
