import assert from 'node:assert/strict';
import { test } from 'node:test';
import { activityWindow } from '../src/features/overview/activity.ts';
import { formatAmount, formatCount, formatScore } from '../src/lib/format.ts';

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

test('displayed scores never contradict the severity thresholds', () => {
  for (const [score, text] of [
    [94.96, '94.9'], [94.99999999999999, '94.9'], [95, '95.0'], [98.96551724137932, '98.9'],
    [98.99999999999999, '98.9'], [99, '99.0'], [99.97, '99.9'], [100, '100.0'], [0, '0.0'], [0.04, '0.0'],
  ]) assert.equal(formatScore(score), text);
  for (let tenths = 0; tenths <= 1000; tenths += 1) {
    assert.equal(formatScore(tenths / 10), (tenths / 10).toFixed(1));
  }
  // Every score the frozen calibration can produce: 100 * k / validation events.
  for (const events of [1735, 273, 870]) {
    for (let lower = 0; lower <= events; lower += 1) {
      const score = 100 * lower / events;
      for (const threshold of [95, 99]) assert.equal(Number(formatScore(score)) >= threshold, score >= threshold);
    }
  }
});
