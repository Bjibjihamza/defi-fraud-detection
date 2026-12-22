import { get } from '../../api/client';
import type { Operation, Severity } from '../../api/types';

export interface NetworkEvent {
  event_id: string;
  chain_id: number;
  tx_hash: string;
  log_index: number;
  block_number: number;
  block_timestamp: string;
  revision: number;
  canonical: true;
  operation: Operation;
  actor: string;
  source: string;
  target: string;
  amount_raw: string;
  loan_id: string | null;
  prediction_status: 'SCORED' | 'PENDING';
  risk_score: number | null;
  severity: Severity | null;
  model_version: string | null;
  scored_at: string | null;
  alert_id: string | null;
  proof_status: 'PENDING' | 'SUBMITTED' | 'CONFIRMED' | 'FAILED' | null;
  anchor_tx_hash: string | null;
  anchor_block: number | null;
  confirmed_at: string | null;
  anchor_orphaned_at: string | null;
  run_id: string | null;
}

export interface Entity {
  address: string;
  type: 'wallet' | 'contract';
  label: string | null;
  role: 'actor' | 'recipient' | 'lending_protocol' | null;
  lifetime: {
    incoming_count: number; outgoing_count: number;
    incoming_raw: string; outgoing_raw: string;
    counterparties: number; elevated_alerts: number; critical_alerts: number;
    latest_at: string; active_loans: number; outstanding_raw: string;
  } | null;
}

export interface Snapshot {
  schema_version: 1;
  chain_id: number;
  contract_address: string;
  token_decimals: number;
  revision: number;
  published_block: number | null;
  latest_event_at: string | null;
  window_start: string | null;
  total_events: number;
  matched_events: number;
  truncated: boolean;
  labels_available: boolean;
  entities: Entity[];
  events: NetworkEvent[];
  runs: { run_id: string; kind: 'manual' | 'campaign' | 'dashboard'; created_at: string; events: number }[];
}

export const readNetwork = (query: string, signal: AbortSignal) =>
  get<Snapshot>(`network${query && `?${query}`}`, signal);
