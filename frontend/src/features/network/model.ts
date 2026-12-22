import type { Operation, Severity } from '../../api/types';
import type { Entity, NetworkEvent, Snapshot } from './api';

/** Pure graph calculations. Token totals use BigInt; floats only drive visual sizes. */

export type Risk = Severity | 'PENDING';
export type Mode = 'individual' | 'aggregated';
export const RISKS: Risk[] = ['NORMAL', 'ELEVATED', 'CRITICAL', 'PENDING'];
export const OPERATIONS: Operation[] = ['PAYMENT', 'LOAN_ISSUED', 'LOAN_REPAID'];
export const MAX_DRAWN_EVENTS = 300;

export const riskOf = (event: NetworkEvent): Risk => event.severity ?? 'PENDING';

export interface Relation {
  id: string;
  source: string;
  target: string;
  operation: Operation;
  events: NetworkEvent[];
  total: bigint;
  risks: Record<Risk, number>;
  /** Highest severity among scored events. PENDING only when none is scored. */
  risk: Risk;
  maxScore: number | null;
  earliest: string;
  latest: string;
}

export function countRisks(events: NetworkEvent[]) {
  const risks: Record<Risk, number> = { NORMAL: 0, ELEVATED: 0, CRITICAL: 0, PENDING: 0 };
  for (const event of events) risks[riskOf(event)] += 1;
  return risks;
}

export const sum = (events: NetworkEvent[]) =>
  events.reduce((total, event) => total + BigInt(event.amount_raw), 0n);

export const relationId = ({ source, target, operation }: NetworkEvent) => `${source}>${target}>${operation}`;

export function aggregate(events: NetworkEvent[]): Relation[] {
  const groups = new Map<string, NetworkEvent[]>();
  for (const event of events) {
    const id = relationId(event);
    const group = groups.get(id);
    if (group) group.push(event);
    else groups.set(id, [event]);
  }
  return [...groups].map(([id, members]) => {
    const risks = countRisks(members);
    const scores = members.flatMap(({ risk_score }) => risk_score === null ? [] : [risk_score]);
    const times = members.map(({ block_timestamp }) => block_timestamp)
      .sort((a, b) => Date.parse(a) - Date.parse(b));
    const { source, target, operation } = members[0];
    return {
      id, source, target, operation, events: members, total: sum(members), risks,
      risk: (['CRITICAL', 'ELEVATED', 'NORMAL'] as const).find((risk) => risks[risk]) ?? 'PENDING',
      maxScore: scores.length ? Math.max(...scores) : null,
      earliest: times[0], latest: times[times.length - 1],
    };
  });
}

export interface GraphNode { id: string; type: Entity['type']; label: string; name: string; count: number; radius: number }
export interface GraphLink {
  id: string; source: string; target: string; operation: Operation; risk: Risk;
  width: number; offset: number; label: string; description: string; events: string[];
}

/** Square-root scale with fixed bounds, so one large value cannot dominate the view. */
export function bounded(value: number, max: number, low: number, high: number) {
  return max > 0 ? low + (high - low) * Math.sqrt(Math.min(1, Math.max(0, value / max))) : low;
}

export const shortAddress = (address: string) => `${address.slice(0, 6)}…${address.slice(-4)}`;
export const nameOf = (address: string, entities: Entity[]) =>
  entities.find((entity) => entity.address === address)?.label ?? shortAddress(address);

const operationNames: Record<Operation, string> = {
  PAYMENT: 'Payment', LOAN_ISSUED: 'Loan issued', LOAN_REPAID: 'Loan repaid',
};

export function buildGraph(events: NetworkEvent[], entities: Entity[], mode: Mode, decimals: number) {
  const counts = new Map<string, number>();
  for (const { source, target } of events) {
    for (const id of new Set([source, target])) counts.set(id, (counts.get(id) ?? 0) + 1);
  }
  const known = new Map(entities.map((entity) => [entity.address, entity]));
  const busiest = Math.max(0, ...counts.values());
  const nodes: GraphNode[] = [...counts].map(([id, count]) => {
    const entity = known.get(id);
    return {
      id, count, type: entity?.type ?? 'wallet', name: nameOf(id, entities),
      label: entity?.label ?? shortAddress(id), radius: bounded(count, busiest, 13, 32),
    };
  }).sort((a, b) => a.id < b.id ? -1 : 1);

  const items = mode === 'aggregated'
    ? aggregate(events).map((relation) => ({
        ...relation, value: Number(relation.total), label: `${operationNames[relation.operation]} ×${relation.events.length}`,
        members: relation.events.map(({ event_id }) => event_id),
      }))
    // Oldest first keeps an event's place in the bundle when newer events arrive.
    : events.slice(0, MAX_DRAWN_EVENTS).reverse().map((event) => ({
        id: event.event_id, source: event.source, target: event.target, operation: event.operation,
        risk: riskOf(event), value: Number(event.amount_raw), label: '', members: [event.event_id],
      }));
  const largest = Math.max(0, ...items.map(({ value }) => value));
  const lanes = new Map<string, number>();
  for (const { source, target } of items) lanes.set(`${source}>${target}`, (lanes.get(`${source}>${target}`) ?? 0) + 1);
  const used = new Map<string, number>();
  const links: GraphLink[] = items.map(({ value, members, ...item }) => {
    const lane = `${item.source}>${item.target}`;
    const index = used.get(lane) ?? 0;
    used.set(lane, index + 1);
    const spacing = mode === 'aggregated' ? 26 : Math.min(9, 130 / lanes.get(lane)!);
    return {
      id: item.id, source: item.source, target: item.target, operation: item.operation, risk: item.risk,
      label: item.label, events: members, width: bounded(value, largest, 1.2, 7),
      // Always bend to the left of travel. Opposite directions therefore never overlap.
      offset: 14 + index * spacing,
      description: `${operationNames[item.operation]}, ${nameOf(item.source, entities)} to ${nameOf(item.target, entities)}, ${
        (value / 10 ** decimals).toLocaleString('en-US', { maximumFractionDigits: 3 })} DUSD, ${item.risk.toLowerCase()}`,
    };
  });
  return { nodes, links };
}

export interface Point { x: number; y: number }

/** Quadratic curve from one node boundary to another, passing `offset` left of the midpoint. */
export function curve(from: Point, to: Point, startGap: number, endGap: number, offset: number) {
  const dx = to.x - from.x;
  const dy = to.y - from.y;
  const length = Math.hypot(dx, dy) || 1;
  const middle = { x: (from.x + to.x) / 2 + dy / length * offset, y: (from.y + to.y) / 2 - dx / length * offset };
  const control = { x: 2 * middle.x - (from.x + to.x) / 2, y: 2 * middle.y - (from.y + to.y) / 2 };
  const step = (origin: Point, gap: number) => {
    const distance = Math.hypot(control.x - origin.x, control.y - origin.y) || 1;
    return { x: origin.x + (control.x - origin.x) / distance * gap, y: origin.y + (control.y - origin.y) / distance * gap };
  };
  const start = step(from, startGap);
  const end = step(to, endGap);
  const f = (value: number) => value.toFixed(1);
  return { path: `M${f(start.x)},${f(start.y)}Q${f(control.x)},${f(control.y)} ${f(end.x)},${f(end.y)}`, middle };
}

export function walletView(address: string, events: NetworkEvent[]) {
  const own = events.filter(({ source, target }) => source === address || target === address);
  const incoming = own.filter(({ target }) => target === address);
  const outgoing = own.filter(({ source }) => source === address);
  const peers = new Map<string, number>();
  for (const { source, target } of own) {
    const peer = source === address ? target : source;
    peers.set(peer, (peers.get(peer) ?? 0) + 1);
  }
  return {
    events: own, incoming: incoming.length, outgoing: outgoing.length,
    incomingRaw: sum(incoming), outgoingRaw: sum(outgoing), risks: countRisks(own),
    peers: [...peers].sort((a, b) => b[1] - a[1] || (a[0] < b[0] ? -1 : 1)),
  };
}

export interface Changes { added: string[]; replaced: number; scored: number; proofs: number; left: number }

/** Compare two backend snapshots of the same query by stable event identity. */
export function compare(previous: Snapshot, next: Snapshot): Changes {
  const before = new Map(previous.events.map((event) => [event.event_id, event]));
  const changes: Changes = { added: [], replaced: 0, scored: 0, proofs: 0, left: 0 };
  for (const event of next.events) {
    const old = before.get(event.event_id);
    before.delete(event.event_id);
    if (!old) changes.added.push(event.event_id);
    else if (old.revision !== event.revision) changes.replaced += 1;
    else {
      if (old.severity !== event.severity) changes.scored += 1;
      if (old.proof_status !== event.proof_status) changes.proofs += 1;
    }
  }
  changes.left = before.size;
  return changes;
}

export function uniqueEvents(events: NetworkEvent[]) {
  return [...new Map(events.map((event) => [event.event_id, event])).values()];
}
