import assert from 'node:assert/strict';
import { test } from 'node:test';
import { LABEL_HEIGHT, labelPoint, narrow, roundedPath, route, spreadLabels, wide } from '../src/features/infrastructure/layout.ts';
import { age, compareStatus, formatMs, shownState, stages, trace } from '../src/features/infrastructure/model.ts';

// tests/test_phase67.py checks these names against the declared topology of the API.
const nodes = Object.keys(wide.places).map((id) => ({ id }));
const routes = Object.keys(wide.routes);

test('both layouts place the same nodes, and every route has two placed ends', () => {
  assert.equal(nodes.length, 20);
  for (const layout of [wide, narrow]) {
    assert.deepEqual(Object.keys(layout.places).sort(), nodes.map(({ id }) => id).sort(), layout.name);
    assert.deepEqual(Object.keys(layout.routes).sort(), [...routes].sort(), layout.name);
    for (const id of routes) for (const end of id.split('>')) assert.ok(layout.places[end], id);
  }
});

test('no two components overlap, and children stay inside their container', () => {
  const box = ({ x, y, width, height }) => ({ left: x - width / 2, right: x + width / 2, top: y - height / 2, bottom: y + height / 2 });
  const parents = { AuditRegistry: 'anvil', DeFiPlatform: 'anvil', 'transactions.onchain': 'kafka', 'transactions.offchain': 'kafka', 'transactions.enriched': 'kafka', 'alerts.critical': 'kafka' };
  for (const layout of [wide, narrow]) {
    const all = Object.entries(layout.places).map(([id, place]) => [id, box(place)]);
    for (const [first, a] of all) {
      assert.ok(a.left >= 0 && a.top >= 0 && a.right <= layout.width && a.bottom <= layout.height, `${layout.name} ${first}`);
      for (const [second, b] of all) {
        if (first === second) continue;
        if (parents[first] === second) assert.ok(a.left > b.left && a.right < b.right && a.top > b.top && a.bottom < b.bottom, first);
        else if (parents[second] !== first) assert.ok(a.right <= b.left || b.right <= a.left || a.bottom <= b.top || b.bottom <= a.top, `${layout.name} ${first} ${second}`);
      }
    }
  }
});

test('connections are orthogonal and cross no unrelated component', () => {
  for (const layout of [wide, narrow]) for (const [id, path] of Object.entries(layout.routes)) {
    const [from, to] = id.split('>');
    const points = route(layout.places, from, to, path);
    points.slice(1).forEach((end, index) => {
      const start = points[index];
      assert.ok(Math.abs(start.x - end.x) < 0.01 || Math.abs(start.y - end.y) < 0.01, `${layout.name} ${id} ${JSON.stringify(points)}`);
      for (const [name, place] of Object.entries(layout.places)) {
        if (name === from || name === to || layout.places[name].height > 100) continue;
        const inside = (low, high, center, size) => Math.max(low, high) > center - size / 2 + 1 && Math.min(low, high) < center + size / 2 - 1;
        assert.ok(!(inside(start.x, end.x, place.x, place.width) && inside(start.y, end.y, place.y, place.height)), `${layout.name} ${id} crosses ${name}`);
      }
    });
  }
});

test('connections stay attached and orthogonal after a node is moved', () => {
  const places = { ...wide.places, collector: { ...wide.places.collector, x: 500, y: 420 } };
  for (const id of routes.filter((name) => name.includes('collector'))) {
    const points = route(places, ...id.split('>'), wide.routes[id]);
    points.slice(1).forEach((end, index) => assert.ok(Math.abs(points[index].x - end.x) < 0.01 || Math.abs(points[index].y - end.y) < 0.01, id));
  }
  assert.equal(roundedPath([{ x: 0, y: 0 }, { x: 100, y: 0 }, { x: 100, y: 50 }], 10), 'M0,0L90,0Q100,0 100,10L100,50');
  assert.deepEqual(labelPoint([{ x: 0, y: 0 }, { x: 100, y: 0 }, { x: 100, y: 50 }]), { x: 50, y: 0 });
});

test('labels neither cover each other nor leave the drawing', () => {
  const placed = spreadLabels([{ id: 'a', x: 50, y: 50, width: 80 }, { id: 'b', x: 60, y: 52, width: 80 }, { id: 'c', x: 10, y: 54, width: 80 }, { id: 'd', x: 300, y: 50, width: 80 }], 320);
  const points = [...placed.values()];
  assert.ok(points.every(({ x }) => x - 40 >= 0 && x + 40 <= 320));
  assert.equal(new Set(['a', 'b', 'c'].map((id) => placed.get(id).y)).size, 3);
  assert.ok(placed.get('b').y - placed.get('a').y >= LABEL_HEIGHT);
  assert.equal(placed.get('d').y, 46);
});

const graph = {
  nodes: [{ id: 'broker', parent: null }, { id: 'topic', parent: 'broker' }, ...['producer', 'consumer', 'store', 'sink'].map((id) => ({ id, parent: null }))],
  edges: [['producer', 'topic'], ['topic', 'consumer'], ['consumer', 'sink'], ['producer', 'store', true], ['consumer', 'store', true]].map(([from, to, two_way = false]) => ({ id: `${from}>${to}`, source: from, target: to, two_way })),
};
const traced = (id, mode) => [...trace(id, mode, graph.nodes, graph.edges)].sort();

test('tracing follows the data and does not spread through the shared database', () => {
  assert.deepEqual(traced('producer', 'downstream'), ['consumer', 'consumer>sink', 'producer', 'producer>topic', 'sink', 'topic', 'topic>consumer']);
  assert.deepEqual(traced('sink', 'upstream'), ['consumer', 'consumer>sink', 'producer', 'producer>topic', 'sink', 'topic', 'topic>consumer']);
  assert.deepEqual(traced('store', 'direct'), ['consumer', 'consumer>store', 'producer', 'producer>store', 'store']);
  assert.deepEqual(traced('store', 'upstream'), ['store']);
  assert.deepEqual(traced('broker', 'direct'), ['broker', 'consumer', 'producer', 'producer>topic', 'topic', 'topic>consumer']);
  assert.deepEqual(traced('producer>store', 'downstream'), ['producer', 'producer>store', 'store']);
  assert.deepEqual(traced('unknown', 'direct'), []);
});

const status = (counts, block = 10) => ({
  chain: block === null ? null : { latest_block: block }, services: { api: { state: 'HEALTHY' } },
  stages: counts && Object.entries(counts).map(([id, count]) => ({ id, count, last_event_id: `${id}-event` })),
});

test('activity is reported only for new records or a new block', () => {
  assert.deepEqual(compareStatus(status({ inference: 5 }), status({ inference: 5 }), 1), []);
  const [block, scored] = compareStatus(status({ inference: 5 }), status({ inference: 7 }, 12), 1);
  assert.deepEqual([block.text, block.parts], ['Block 12 observed', ['anvil']]);
  assert.deepEqual([scored.text, scored.event], ['ML inference: 2 more predictions', 'inference-event']);
  assert.ok(scored.parts.every((id) => nodes.some((node) => node.id === id) || routes.includes(id)));
  const [fewer] = compareStatus(status({ alert: 5 }), status({ alert: 4 }), 1);
  assert.deepEqual([fewer.text, fewer.parts], ['Alert generation: 1 fewer alerts', []]);
  // After an outage there is nothing to compare with, so nothing is claimed.
  assert.deepEqual(compareStatus(status(null, null), status({ inference: 7 }, 12), 1), []);
  assert.deepEqual(compareStatus(status({ inference: 7 }, 12), status(null, null), 1), []);
});

test('every stage highlights declared parts only', () => {
  for (const { parts } of Object.values(stages)) for (const id of parts) assert.ok(nodes.some((node) => node.id === id) || routes.includes(id), id);
});

test('old or missing observations never look healthy', () => {
  assert.equal(shownState(status({}), 'api', false), 'HEALTHY');
  assert.equal(shownState(status({}), 'api', true), 'STALE');
  assert.equal(shownState(status({}), 'other', false), 'UNKNOWN');
  assert.equal(shownState(undefined, 'api', false), 'UNKNOWN');
});

test('durations and ages keep missing values apart from zero', () => {
  assert.deepEqual([null, 0, 8.25, 134, 1464, 32341].map(formatMs), ['—', '0.0 ms', '8.3 ms', '134 ms', '1.46 s', '32.3 s']);
  assert.equal(age('2026-12-23T00:00:00Z', '2026-12-23T00:00:40Z'), '40 seconds');
});
