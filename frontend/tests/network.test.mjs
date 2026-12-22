import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
  MAX_DRAWN_EVENTS, aggregate, bounded, buildGraph, compare, curve, uniqueEvents, walletView,
} from '../src/features/network/model.ts';

// Isolated fixtures. They never reach the running application.
const [A, B, POOL] = ['a', 'b', 'c'].map((digit) => `0x${digit.repeat(40)}`);
let serial = 0;
function event(source, target, operation, amount, severity, extra = {}) {
  serial += 1;
  return {
    event_id: `31337:0x${String(serial).padStart(64, '0')}:1`, source, target, operation,
    amount_raw: amount, severity, risk_score: severity ? { NORMAL: 10, ELEVATED: 96, CRITICAL: 99.5 }[severity] : null,
    block_timestamp: new Date(Date.UTC(2026, 0, 1) + serial * 1000).toISOString(),
    revision: 0, proof_status: null, ...extra,
  };
}

test('aggregates keep direction, operation, exact totals and every severity count', () => {
  const events = [
    event(A, B, 'PAYMENT', '100000000000000000000000001', 'NORMAL'),
    event(A, B, 'PAYMENT', '2', 'CRITICAL'),
    event(A, B, 'PAYMENT', '3', null),
    event(B, A, 'PAYMENT', '5', 'NORMAL'),
    event(POOL, A, 'LOAN_ISSUED', '7', null),
    event(A, POOL, 'LOAN_REPAID', '7', 'ELEVATED'),
  ];
  const relations = aggregate(events);
  assert.equal(relations.length, 4);
  const [forward, reverse, loan] = relations;
  assert.equal(forward.total, 100000000000000000000000006n);
  assert.deepEqual(forward.risks, { NORMAL: 1, ELEVATED: 0, CRITICAL: 1, PENDING: 1 });
  assert.equal(forward.risk, 'CRITICAL');
  assert.equal(forward.maxScore, 99.5);
  assert.equal(forward.earliest, events[0].block_timestamp);
  assert.equal(forward.latest, events[2].block_timestamp);
  assert.equal(reverse.total, 5n);
  assert.equal(loan.risk, 'PENDING');
  assert.equal(loan.maxScore, null);
});

test('individual mode draws one uniquely placed edge for each event', () => {
  const events = [event(A, B, 'PAYMENT', '1', 'NORMAL'), event(A, B, 'PAYMENT', '1', null), event(B, A, 'PAYMENT', '4', 'NORMAL')];
  const { nodes, links } = buildGraph(events, [], 'individual', 18);
  assert.equal(nodes.length, 2);
  assert.deepEqual(new Set(links.map(({ id }) => id)), new Set(events.map(({ event_id }) => event_id)));
  const forward = links.filter(({ source }) => source === A);
  assert.notEqual(forward[0].offset, forward[1].offset);
  assert.equal(links.find(({ id }) => id === events[1].event_id).risk, 'PENDING');
});

test('opposite directions bend to opposite sides and arrows stop at the node boundary', () => {
  const [left, right] = [{ x: 0, y: 0 }, { x: 100, y: 0 }];
  const there = curve(left, right, 10, 10, 20);
  const back = curve(right, left, 10, 10, 20);
  assert.equal(there.middle.y, -20);
  assert.equal(back.middle.y, 20);
  const [x, y] = there.path.split(' ').at(-1).split(',').map(Number);
  assert.ok(Math.abs(Math.hypot(100 - x, y) - 10) < 0.2);
});

test('visual scales are bounded', () => {
  assert.equal(bounded(1e30, 1e30, 1, 7), 7);
  assert.equal(bounded(0, 0, 1, 7), 1);
  assert.equal(bounded(25, 100, 0, 10), 5);
});

test('wallet views separate directions and counterparties', () => {
  const view = walletView(A, [
    event(A, B, 'PAYMENT', '3', 'NORMAL'), event(B, A, 'PAYMENT', '4', null),
    event(A, POOL, 'LOAN_REPAID', '5', 'CRITICAL'), event(B, POOL, 'LOAN_REPAID', '9', 'NORMAL'),
  ]);
  assert.deepEqual([view.incoming, view.outgoing, view.incomingRaw, view.outgoingRaw], [1, 2, 4n, 8n]);
  assert.deepEqual(view.peers, [[B, 2], [POOL, 1]]);
});

test('snapshots reconcile additions, scoring, proofs, replacements and retractions', () => {
  const [pending, anchored, orphan, moved] = [
    event(A, B, 'PAYMENT', '1', null), event(A, B, 'PAYMENT', '1', 'CRITICAL', { proof_status: 'PENDING' }),
    event(A, B, 'PAYMENT', '1', 'NORMAL'), event(A, B, 'PAYMENT', '1', 'NORMAL'),
  ];
  const added = event(B, A, 'PAYMENT', '1', null);
  const changes = compare({ events: [pending, anchored, orphan, moved] }, { events: [
    { ...pending, severity: 'NORMAL' }, { ...anchored, proof_status: 'CONFIRMED' }, { ...moved, revision: 1 }, added,
  ] });
  assert.deepEqual(changes, { added: [added.event_id], replaced: 1, scored: 1, proofs: 1, left: 1 });
  assert.equal(uniqueEvents([pending, pending, added]).length, 2);
});

test('large result sets stay bounded and fast', () => {
  const wallets = Array.from({ length: 200 }, (_, index) => `0x${String(index).padStart(40, '0')}`);
  const events = Array.from({ length: 1000 }, (_, index) =>
    event(wallets[index % 200], wallets[(index * 7 + 1) % 200], 'PAYMENT', String(index + 1), 'NORMAL'));
  const started = performance.now();
  const individual = buildGraph(events, [], 'individual', 0);
  const relations = aggregate(events);
  assert.equal(individual.links.length, MAX_DRAWN_EVENTS);
  assert.equal(relations.reduce((total, relation) => total + relation.total, 0n), 500500n);
  assert.ok(performance.now() - started < 500);
});
