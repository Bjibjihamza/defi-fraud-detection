import assert from 'node:assert/strict';
import test from 'node:test';
import {
  eventGraphPath, eventPath, explanationPath, here, integrityPath, proofPath, readOrigin, runPath, walletGraphPath,
} from '../src/lib/navigation.ts';

const HASH = `0x${'ab'.repeat(32)}`;
const EVENT = `31337:${HASH}:2`;
const at = (pathname, search = '', state = null) => ({ pathname, search, state, hash: '', key: 'x' });

test('record links carry the complete identity', () => {
  const url = new URL(eventPath(EVENT, 0, 'audit'), 'http://x');
  assert.equal(decodeURIComponent(url.pathname), `/investigation/${EVENT}`);
  assert.deepEqual(Object.fromEntries(url.searchParams), { revision: '0', section: 'audit' });
  assert.ok(!eventPath(EVENT, null).includes('?'), 'an unknown revision is not invented');
  const graph = new URL(eventGraphPath(EVENT), 'http://x').searchParams;
  assert.equal(graph.get('tx'), HASH);
  assert.equal(graph.get('focus'), EVENT);
  assert.equal(new URL(explanationPath(EVENT), 'http://x').searchParams.get('event'), EVENT);
  assert.equal(proofPath(HASH), `/blockchain-audit/proofs/${HASH}`);
  assert.equal(integrityPath(HASH), `/blockchain-audit/lab?alert=${HASH}`);
  assert.equal(walletGraphPath('0x1'), '/transaction-network?wallet=0x1&focus=0x1');
  assert.equal(runPath('r', { tx: HASH }), `/transaction-lab?run=r&tx=${HASH}`);
  assert.equal(runPath('r', 3), '/transaction-lab?run=r&step=3');
});

test('each page can go back in turn', () => {
  const graph = here(at('/transaction-network', '?mode=individual'));
  const event = here(at('/investigation/e', '?revision=0', graph));
  assert.deepEqual(event, { from: '/investigation/e?revision=0', back: { from: '/transaction-network?mode=individual' } });
  assert.deepEqual(readOrigin(event).back, graph);
});

test('origins stay bounded and inside the application', () => {
  let state;
  for (let index = 0; index < 50; index += 1) state = here(at(`/p${index}`, '', state));
  let depth = 0;
  for (let origin = state; origin; origin = origin.back) depth += 1;
  assert.equal(depth, 8);
  for (const from of ['//evil.example', '/\\evil.example', 'https://evil.example', 'javascript:alert(1)', 7, undefined]) {
    assert.equal(readOrigin({ from }), undefined, String(from));
  }
});
