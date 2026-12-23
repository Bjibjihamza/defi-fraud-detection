import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
  CANDIDATE_KEYS, FEATURE_FACTS, LEVELS, PLOTTED, checkState, choose, percent, pointAt, precisionRecall, rates, ratio, roc,
} from '../src/features/ml/model.ts';
import { FEATURE_GROUPS } from '../src/features/investigation/model.ts';

// Four events: scores 10 (normal), 20 (anomalous), 30 (normal), 40 (anomalous).
const points = [[10, 0, 2, 0, 2], [20, 1, 1, 0, 2], [30, 1, 1, 1, 1], [40, 2, 0, 1, 1]];

test('rates follow from the counts and stay undefined without a denominator', () => {
  assert.deepEqual(rates([95, 4235, 205, 1059, 501]), {
    precision: 501 / 706, recall: 501 / 1560, falsePositiveRate: 205 / 4440, f1: 1002 / 2266, flagged: 706, total: 6000,
  });
  assert.equal(rates([99, 5, 0, 0, 0]).precision, null);
  assert.equal(rates([99, 5, 0, 0, 0]).recall, null);
});

test('curves start at the strictest threshold and enclose the right area', () => {
  const pr = precisionRecall(points);
  assert.deepEqual(pr, [[0, 1], [0.5, 1], [0.5, 0.5], [1, 2 / 3], [1, 0.5]]);
  const area = pr.slice(1).reduce((sum, [recall, precision], index) => sum + (recall - pr[index][0]) * precision, 0);
  assert.ok(Math.abs(area - 5 / 6) < 1e-12);
  const line = roc(points);
  assert.deepEqual([line[0], line.at(-1)], [[0, 0], [1, 1]]);
  const auc = line.slice(1).reduce((sum, [x, y], index) => sum + (x - line[index][0]) * (y + line[index][1]) / 2, 0);
  assert.equal(auc, 0.75);
  assert.deepEqual(precisionRecall([]), []);
});

test('percentages never round to a false certainty', () => {
  assert.equal(percent(0.32115), '32.12%');
  assert.equal(percent(1), '100.00%');
  assert.equal(percent(0.99999), '99.99%');
  assert.equal(percent(0), '0.00%');
  assert.equal(percent(0.00001), '< 0.01%');
  assert.equal(percent(null), 'Not defined');
  assert.equal(ratio(null), 'Not defined');
});

test('choices from the URL accept only own keys', () => {
  assert.equal(choose(LEVELS, 'critical', 'elevated'), 'critical');
  for (const value of ['toString', '__proto__', '', null]) assert.equal(choose(LEVELS, value, 'elevated'), 'elevated');
});

test('checks pass only when every record passed', () => {
  assert.equal(checkState({ passed: 5, total: 5 }), 'passed');
  assert.equal(checkState({ passed: 4, total: 5 }), 'exceptions');
  assert.equal(checkState({ passed: 0, total: 0 }), 'empty');
});

test('the explored threshold uses the nearest stored point', () => {
  assert.equal(pointAt(points, 40)[0], 40);
  assert.equal(pointAt(points, 26)[0], 30);
});

test('all 11 features are documented and four models are compared', () => {
  const keys = FEATURE_GROUPS.flatMap(({ features }) => features).map(({ key }) => key);
  assert.deepEqual(Object.keys(FEATURE_FACTS).sort(), keys.sort());
  assert.equal(PLOTTED.length, 10);
  assert.equal(CANDIDATE_KEYS.length, 4);
});
