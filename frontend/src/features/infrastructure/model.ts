import type { EdgeKind, NodeKind, ObservedState, StageId, Status, TopologyEdge, TopologyNode } from './api';

export const HOME = '/infrastructure';
export type Trace = 'direct' | 'upstream' | 'downstream';

export const stateLabels: Record<ObservedState, string> = {
  HEALTHY: 'Healthy', DEGRADED: 'Degraded', UNAVAILABLE: 'Unavailable', UNKNOWN: 'Unknown', STALE: 'Stale',
};
export const stateTones = { HEALTHY: 'normal', DEGRADED: 'elevated', UNAVAILABLE: 'critical', UNKNOWN: 'muted', STALE: 'chain' } as const;
export const kindLabels: Record<NodeKind, string> = {
  FRONTEND: 'Frontend', API: 'API', WORKER: 'Worker', CHAIN: 'Blockchain node', BROKER: 'Message broker', DATABASE: 'Database',
  CONTRACT: 'Smart contract', TOPIC: 'Kafka topic', FILES: 'Files',
};
export const edgeLabels: Record<EdgeKind, string> = {
  HTTP: 'HTTP request', RPC: 'RPC call', BLOCKCHAIN_WRITE: 'Blockchain write', KAFKA_PRODUCE: 'Kafka production',
  KAFKA_CONSUME: 'Kafka consumption', DATABASE: 'Database access', FILE: 'File access',
};
export const groupLabels: Record<string, string> = {
  APPLICATION: 'Application layer', BLOCKCHAIN: 'Blockchain layer', INGESTION: 'Data ingestion', STREAMING: 'Streaming layer',
  PROCESSING: 'Stream processing', MACHINE_LEARNING: 'Machine learning', AUDIT: 'Cryptographic audit', PERSISTENCE: 'Data persistence',
};

/** What each stored record proves: which parts handled it. Used only when a count changes. */
export const stages: Record<StageId, { title: string; unit: string; about: string; parts: string[] }> = {
  execution: { title: 'Blockchain execution', unit: 'Lab receipts', about: 'Receipts recorded for Lab transactions. Command-line campaigns do not record receipts here.',
    parts: ['simulation-runner', 'DeFiPlatform', 'simulation-runner>DeFiPlatform'] },
  collection: { title: 'Event collection', unit: 'events collected', about: 'Contract events that the collector stored for publishing.',
    parts: ['collector', 'DeFiPlatform>collector', 'collector>transactions.onchain'] },
  ingestion: { title: 'Ingestion', unit: 'events ingested', about: 'Events that the enricher read from Kafka and stored.',
    parts: ['enricher', 'transactions.onchain', 'transactions.onchain>enricher'] },
  correlation: { title: 'Correlation', unit: 'events with a session', about: 'Events joined with their off-chain session.',
    parts: ['enricher', 'session-producer', 'transactions.offchain', 'session-producer>transactions.offchain', 'transactions.offchain>enricher'] },
  features: { title: 'Feature engineering', unit: 'feature vectors', about: 'Events with the 11 model inputs stored.',
    parts: ['enricher', 'transactions.enriched', 'enricher>transactions.enriched'] },
  inference: { title: 'ML inference', unit: 'predictions', about: 'Current events scored by the frozen model.',
    parts: ['ml-worker', 'transactions.enriched>ml-worker'] },
  alert: { title: 'Alert generation', unit: 'alerts', about: 'Elevated and critical predictions.', parts: ['ml-worker', 'ml-worker>postgres'] },
  evidence: { title: 'Evidence creation', unit: 'evidence files', about: 'Critical alerts with a stored evidence file.',
    parts: ['audit-worker', 'alerts.critical', 'evidence-files', 'ml-worker>alerts.critical', 'alerts.critical>audit-worker', 'audit-worker>evidence-files'] },
  anchoring: { title: 'Audit anchoring', unit: 'confirmed proofs', about: 'Critical alerts with a confirmed anchor on the chain.',
    parts: ['audit-worker', 'AuditRegistry', 'audit-worker>AuditRegistry'] },
};

export interface Change { id: string; text: string; parts: string[]; event: string | null; seen: number }
export const MAX_CHANGES = 12;

/** Differences between two answers of the API. Nothing is reported without a stored record or a new block. */
export function compareStatus(previous: Status, next: Status, seen: number): Change[] {
  const changes: Change[] = [];
  const add = (id: string, text: string, parts: string[], event: string | null = null) => changes.push({ id: `${seen}-${id}`, text, parts, event, seen });
  if (previous.chain && next.chain && next.chain.latest_block > previous.chain.latest_block) {
    add('block', `Block ${next.chain.latest_block} observed`, ['anvil']);
  }
  for (const stage of next.stages ?? []) {
    const before = previous.stages?.find(({ id }) => id === stage.id);
    if (!before || stage.count === before.count) continue;
    const difference = stage.count - before.count;
    const { title, unit, parts } = stages[stage.id];
    // Fewer current records means a reorganization, which is not activity of this stage.
    if (difference > 0) add(stage.id, `${title}: ${difference} more ${unit}`, parts, stage.last_event_id);
    else add(stage.id, `${title}: ${-difference} fewer ${unit}`, []);
  }
  return changes;
}

/** Everything a selection highlights. Contracts and topics count as part of their container. */
export function trace(selected: string, mode: Trace, nodes: TopologyNode[], edges: TopologyEdge[]): Set<string> {
  const result = new Set<string>();
  const edge = edges.find(({ id }) => id === selected);
  if (edge) return new Set([edge.id, edge.source, edge.target]);
  if (!nodes.some(({ id }) => id === selected)) return result;
  const start = new Set([selected, ...nodes.filter(({ parent }) => parent === selected).map(({ id }) => id)]);
  for (const id of start) result.add(id);
  if (mode === 'direct') {
    for (const item of edges) if (start.has(item.source) || start.has(item.target)) for (const id of [item.id, item.source, item.target]) result.add(id);
    return result;
  }
  // Two-way requests, such as database access, have no single direction. Following them would connect everything.
  const [from, to] = mode === 'downstream' ? ['source', 'target'] as const : ['target', 'source'] as const;
  const queue = [...start];
  while (queue.length) {
    const current = queue.pop()!;
    for (const item of edges) {
      if (item.two_way || item[from] !== current) continue;
      result.add(item.id);
      if (!result.has(item[to])) { result.add(item[to]); queue.push(item[to]); }
    }
  }
  return result;
}

/** A state is only as current as the last answer. Old answers never keep showing a healthy service. */
export function shownState(status: Status | undefined, service: string, stale: boolean): ObservedState {
  const observed = status?.services[service];
  if (!observed) return 'UNKNOWN';
  return stale ? 'STALE' : observed.state;
}

export function formatMs(value: number | null) {
  if (value === null) return '—';
  if (Math.abs(value) >= 10_000) return `${(value / 1000).toFixed(1)} s`;
  if (Math.abs(value) >= 1000) return `${(value / 1000).toFixed(2)} s`;
  return `${value.toFixed(Math.abs(value) < 10 ? 1 : 0)} ms`;
}

/** Time between two recorded instants, in words. */
export function age(from: string, to: string) {
  const seconds = Math.max(0, (Date.parse(to) - Date.parse(from)) / 1000);
  if (seconds < 1.5) return 'about 1 second';
  if (seconds < 90) return `${Math.round(seconds)} seconds`;
  if (seconds < 5400) return `${Math.round(seconds / 60)} minutes`;
  if (seconds < 172_800) return `${Math.round(seconds / 3600)} hours`;
  return `${Math.round(seconds / 86_400)} days`;
}
