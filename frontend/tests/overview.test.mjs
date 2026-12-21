import assert from 'node:assert/strict';
import { test } from 'node:test';
import { activityWindow } from '../src/features/overview/activity.ts';
import { formatAmount, formatCount } from '../src/lib/format.ts';

test('raw amounts retain all token digits', () => {
  assert.equal(formatAmount('33333333333333333333', 18), '33.333333333333333333');
  assert.equal(formatAmount('1', 18), '0.000000000000000001');
  assert.equal(formatAmount('789012345678901234567890', 0), '789,012,345,678,901,234,567,890');
  assert.equal(formatAmount('0000', 18), '0');
  assert.equal(formatCount(null), '—');
  assert.equal(formatCount(0), '0');
});

test('activity is ordered, windowed by indexed UTC time and preserves event totals', () => {
  const buckets = [
    { hour: '2026-12-21T02:00:00Z', operation: 'PAYMENT', count: 2 },
    { hour: '2026-12-20T01:00:00Z', operation: 'LOAN_ISSUED', count: 3 },
    { hour: '2026-12-21T02:00:00Z', operation: 'LOAN_ISSUED', count: 1 },
  ];
  const short = activityWindow(buckets, 24);
  const long = activityWindow(buckets, 48);
  assert.equal(short.length, 24);
  assert.equal(long.length, 26);
  assert.equal(short[0].PAYMENT, 0);
  assert.equal(short.at(-1).PAYMENT, 2);
  assert.equal(long.reduce((count, hour) => count + hour.LOAN_ISSUED, 0), 4);
  assert.deepEqual(activityWindow([], 24), []);
});
