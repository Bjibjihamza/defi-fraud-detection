import { get } from '../../api/client';

export type ObservedState = 'HEALTHY' | 'DEGRADED' | 'UNAVAILABLE' | 'UNKNOWN' | 'STALE';
export type EdgeKind = 'HTTP' | 'RPC' | 'DATABASE' | 'FILE' | 'KAFKA_PRODUCE' | 'KAFKA_CONSUME' | 'BLOCKCHAIN_WRITE';
export type NodeKind = 'FRONTEND' | 'API' | 'WORKER' | 'CHAIN' | 'BROKER' | 'DATABASE' | 'CONTRACT' | 'TOPIC' | 'FILES';
export type SourceId = 'postgres' | 'kafka' | 'anvil' | 'sentinel' | 'dashboard';
export type StageId = 'execution' | 'collection' | 'ingestion' | 'correlation' | 'features' | 'inference' | 'alert' | 'evidence' | 'anchoring';

export interface TopologyNode { id: string; label: string; group: string; kind: NodeKind; role: string; parent: string | null; service: boolean }
export interface TopologyEdge { id: string; source: string; target: string; kind: EdgeKind; label: string; detail: string; code: string; two_way: boolean }
export interface Container {
  kind: 'SERVICE' | 'JOB' | 'TOOL'; image: string | null; networks: string[]; ports: { host: string; published: number; target: number }[];
  mounts: { type: 'bind' | 'volume'; source: string; target: string; read_only: boolean }[]; restart: string | null; starts_after: Record<string, string>;
  health_check: { interval_seconds: number | null; timeout_seconds: number | null; retries: number | null } | null;
}
export interface Topology {
  schema_version: 1; nodes: TopologyNode[]; edges: TopologyEdge[]; containers: Record<string, Container>;
  networks: Record<string, { driver: string; internal: boolean }>; volumes: string[]; chain_id: number;
  contracts: Record<string, { address: string; block_number: number }> | null;
  collector_confirmations: number | null; audit_confirmations: number | null;
}
export interface Source { ok: boolean; observed_at: string; last_success_at: string | null; elapsed_ms: number | null; error: string | null }
export interface ServiceState {
  state: ObservedState; reason: string; basis: string; observed_at: string; last_healthy_at: string | null; last_activity_at: string | null;
}
export interface Partition { partition: number; has_leader: boolean; start_offset: number | null; end_offset: number | null }
export interface KafkaTopic { name: string; stream: string | null; partitions: Partition[] }
export interface Group {
  service: string; group_id: string; state: string | null; members: number | null; lag: number | null;
  partitions: { topic: string; partition: number; committed_offset: number | null; end_offset: number | null; lag: number | null }[];
}
export interface Kafka { brokers: number; topics: KafkaTopic[]; internal_topics: string[]; groups: Group[]; other_groups: string[] | null }
export interface Outbox { topic: string; stored: number; pending: number; oldest_pending_at: string | null; last_sent_at: string | null }
export interface Stage { id: StageId; count: number; pending: number | null; last_at: string | null; last_event_id: string | null }
export interface Database {
  version: string; started_at: string; migrations: string[]; records: Record<string, number>; outbox: Outbox[]; rejected: number;
  checkpoint: { scanned_block: number; published_block: number; revision: number } | null;
  severities: Record<'NORMAL' | 'ELEVATED' | 'CRITICAL', number>; model_versions: Record<string, number>; thresholds: [number, number][];
  proofs: Partial<Record<'PENDING' | 'SUBMITTED' | 'CONFIRMED' | 'FAILED' | 'CONFLICT' | 'ANCHOR_ORPHANED', number>>; retryable_proofs: number;
  jobs: Record<'QUEUED' | 'RUNNING' | 'SUCCEEDED' | 'FAILED', number>;
}
export interface Chain {
  chain_id: number; latest_block: number; latest_block_hash: string; latest_block_timestamp: string; client_version: string; deployment_verified: boolean;
}
export interface Status {
  schema_version: 1; measured_at: string; api_started_at: string; sources: Record<SourceId, Source>; services: Record<string, ServiceState>;
  chain: Chain | null; kafka: Kafka | null; database: Database | null; stages: Stage[] | null;
}
export interface Timing {
  id: string; section: 'STEP' | 'TOTAL' | 'RELAY'; title: string; start: string; end: string; population: string; note: string | null; count: number;
  minimum_ms: number | null; median_ms: number | null; mean_ms: number | null; p95_ms: number | null; maximum_ms: number | null;
  first_at: string | null; last_at: string | null;
}
export interface Performance {
  schema_version: 1; measured_at: string; p95_minimum_samples: number; timings: Timing[];
  gas_used: { count: number; minimum: number | null; median: number | null; mean: number | null; maximum: number | null }; total_gas: number;
}

export const infrastructureApi = {
  topology: (signal: AbortSignal) => get<Topology>('infrastructure/topology', signal),
  status: (signal: AbortSignal) => get<Status>('infrastructure/status', signal),
  performance: (signal: AbortSignal) => get<Performance>('infrastructure/performance', signal),
};
