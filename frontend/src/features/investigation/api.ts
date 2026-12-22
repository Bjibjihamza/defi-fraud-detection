import { useRef } from 'react';
import { get } from '../../api/client';
import type { Resource } from '../../api/client';
import type { Operation, Page, Proof, Severity, Transaction } from '../../api/types';
import type { Stages } from '../../components/Lifecycle';
import { useLabResource } from '../lab/useLab';
import type { AuditStatus, FeatureValue } from './model';

export interface EventRecord {
  event_id: string; revision: number; canonical: boolean; tx_hash: string;
  block_number: number; block_timestamp: string; operation: Operation;
  source: string; target: string; amount_raw: string;
  risk_score: number | null; severity: Severity | null; model_version: string | null; scored_at: string | null;
  alert_id: string | null; raised_at: string | null; retracted_at: string | null;
  audit_status: AuditStatus; run_id: string | null;
}
export interface Records extends Page<EventRecord> {
  token_decimals: number; contract_address: string;
  labels: Record<string, string>; labels_available: boolean;
}
export interface PriorEvent {
  event_id: string; operation: Operation; source: string; target: string;
  amount_raw: string; block_number: number; block_timestamp: string;
}
export interface History {
  wallet: string;
  operations: { operation: Operation; count: number; total_raw: string; min_raw: string; max_raw: string; latest_at: string }[];
  incoming: { count: number; total_raw: string };
  outgoing: { count: number; total_raw: string };
  counterparty_count: number;
  counterparties: { address: string; sent: number; received: number; latest_at: string }[];
  prior_payments_to_recipient: number | null;
  active_loans: number; loans_issued: number;
  loans: { loan_id: string; principal_raw: string; outstanding_raw: string; issued_at: string; repayments: number }[];
  same_operation: PriorEvent[]; recent: PriorEvent[]; total: number;
}
export interface InvestigationDetail {
  schema_version: 1;
  transaction: Transaction & {
    chain_id: number; actor: string; recipient: string | null;
    log_index: number; tx_index: number; block_hash: string; loan_id: string | null; remaining_debt_raw: string | null;
  };
  source: string; target: string; labels: Record<string, string>; token_decimals: number;
  run: { run_id: string; kind: 'manual' | 'campaign' | 'dashboard' } | null;
  revisions: { revision: number; canonical: boolean; block_hash: string; orphaned_at: string | null; viewable: boolean }[];
  prediction: {
    model_version: string; risk_score: number; severity: Severity;
    elevated_threshold: number; critical_threshold: number;
    scored_at: string; scoring_ms: number; retracted_at: string | null;
  } | null;
  calibration: {
    validation_events: number; elevated_above: number; critical_above: number; lower_scoring_events: number | null;
  } | null;
  features: Record<string, FeatureValue> | null;
  context: {
    missing: boolean | null; session_id: string | null; device_id: string | null;
    submitted_at: string | null; received_at: string | null;
  };
  stages: Stages;
  alert_id: string | null; alert_raised_at: string | null;
  proof: (Proof & {
    digest: string | null; gas_used: number | null; effective_gas_price: string | null; gas_cost_wei: string | null;
    requested_at: string; submitted_at: string | null; receipt_observed_at: string | null; confirmed_at: string | null;
    status: 'PENDING' | 'SUBMITTED' | 'CONFIRMED' | 'FAILED'; issuer: string | null; attempt_count: number;
  }) | null;
  history: History | null;
}
export interface Execution {
  schema_version: 1; latest_block: number;
  receipt: {
    status: 'SUCCESS' | 'REVERTED'; block_number: number; block_hash: string; matches_record: boolean;
    confirmations: number; gas_used: number; effective_gas_price: string; gas_cost_wei: string;
    sender: string; contract_address: string | null; contract_name: string | null;
    events: { name: string; contract: string; address: string; log_index: number; selected: boolean;
      arguments: { name: string; value: string }[] }[];
  } | null;
  registry: { digest: string; issuer: string; matches_record: boolean } | null;
}

const revisionQuery = (revision: string | null) => revision ? `?revision=${encodeURIComponent(revision)}` : '';
export const investigationApi = {
  records: (query: string, signal: AbortSignal) => get<Records>(`investigation/events?${query}`, signal),
  detail: (id: string, revision: string | null, signal: AbortSignal) =>
    get<InvestigationDetail>(`investigation/events/${id}${revisionQuery(revision)}`, signal),
  execution: (id: string, revision: string | null, signal: AbortSignal) =>
    get<Execution>(`investigation/events/${id}/execution${revisionQuery(revision)}`, signal),
};

/** Polls like the Lab, but keeps the previous page visible while a new query loads. */
export function useRetained<T>(read: (signal: AbortSignal) => Promise<T>, interval: number): Resource<T> & { loading: boolean } {
  const current = useLabResource(read, interval);
  const last = useRef<T | undefined>(undefined);
  if (current.data) last.current = current.data;
  return { data: current.data ?? last.current, error: current.error, loading: !current.data && !current.error };
}
