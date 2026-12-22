import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
  FEATURE_COUNT, FEATURE_GROUPS, formatSeconds, pageOf, positionOnScale, readFeature, sortOf, toQuery,
} from '../src/features/investigation/model.ts';

const query = (text) => new URLSearchParams(toQuery(new URLSearchParams(text)));

test('the page describes exactly the 11 stored model inputs', () => {
  const keys = FEATURE_GROUPS.flatMap(({ features }) => features.map(({ key }) => key));
  assert.equal(FEATURE_COUNT, 11);
  assert.deepEqual([...keys].sort(), [
    'active_loans', 'amount', 'amount_ratio', 'avg_amount', 'history_missing', 'new_recipient', 'operation_type',
    'time_since_last_tx', 'tx_count_1h', 'tx_count_1min', 'unique_recipients',
  ]);
});

test('zero, false, missing and unrecorded inputs stay distinct', () => {
  const find = (key) => FEATURE_GROUPS.flatMap(({ features }) => features).find((item) => item.key === key);
  assert.deepEqual(readFeature({ tx_count_1h: 0 }, find('tx_count_1h')), { status: 'available', text: '0 operations' });
  assert.deepEqual(readFeature({ new_recipient: false }, find('new_recipient')), { status: 'available', text: 'No' });
  assert.equal(readFeature({ avg_amount: null }, find('avg_amount')).status, 'missing');
  assert.equal(readFeature({}, find('avg_amount')).status, 'absent');
  assert.equal(readFeature(null, find('amount')).status, 'absent');
  assert.equal(readFeature({ operation_type: 2 }, find('operation_type')).text, 'Loan repaid (code 2)');
});

test('filters combine into one server query and invalid text is ignored', () => {
  const result = query('view=alerts&page=3&operation=PAYMENT&operation=LOAN_REPAID&severity=CRITICAL&wallet=actor-01&min=1.5&minscore=99&audit=CONFIRMED&scope=all&start=2026-12-21T10:00&tx=oops');
  assert.equal(result.get('offset'), '50');
  assert.equal(result.get('alerts_only'), 'true');
  assert.deepEqual(result.getAll('operation'), ['PAYMENT', 'LOAN_REPAID']);
  assert.equal(result.get('min_amount'), '1.5');
  assert.equal(result.get('min_score'), '99');
  assert.equal(result.get('audit_status'), 'CONFIRMED');
  assert.equal(result.get('start'), '2026-12-21T10:00:00.000Z');
  assert.equal(result.has('tx_hash'), false);
  assert.equal(query('minscore=101').has('min_score'), false);
});

test('views have their own default order and pages are bounded', () => {
  assert.equal(sortOf(new URLSearchParams('')).sort, 'time');
  assert.equal(sortOf(new URLSearchParams('view=alerts')).sort, 'detected');
  assert.equal(sortOf(new URLSearchParams('sort=constructor')).sort, 'time');
  assert.equal(pageOf(new URLSearchParams('page=-4')), 1);
  assert.equal(pageOf(new URLSearchParams('page=999999')), 4000);
});

test('score positions and durations are readable', () => {
  assert.equal(positionOnScale(95), 95);
  assert.equal(positionOnScale(95, 90), 50);
  assert.equal(positionOnScale(80, 90), 0);
  assert.equal(formatSeconds(45), '45 s');
  assert.equal(formatSeconds(11582), '3 h 13 min (11,582 s)');
});
