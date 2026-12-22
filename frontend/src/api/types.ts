export type Severity = 'NORMAL' | 'ELEVATED' | 'CRITICAL';
export type Operation = 'PAYMENT' | 'LOAN_ISSUED' | 'LOAN_REPAID';

export interface Page<T> {
  schema_version: 1;
  items: T[];
  total: number;
  limit: number;
  offset: number;
}

export interface Network {
  name: 'Local Anvil';
  chain_id: number;
  contract_address: string;
  token_decimals: number;
}

export interface ActivityBucket {
  hour: string;
  operation: Operation;
  count: number;
}

export interface Metrics {
  schema_version: 1;
  network: Network;
  transactions: number;
  predictions: number;
  alerts: number;
  confirmed_proofs: number;
  operations: Partial<Record<Operation, number>>;
  severities: Partial<Record<Severity, number>>;
  activity: ActivityBucket[];
  checkpoint: { scanned_block: number; published_block: number; revision: number } | null;
  outbox_pending: number;
  rejected_messages: number;
  audit_retries_pending: number;
}

export interface Health {
  schema_version: 1;
  status: 'UP' | 'DEGRADED';
  network: Network | null;
  services: Record<string, { status: 'UP' | 'UNAVAILABLE' | 'STALE'; detail: string | null }>;
  latest_block: number | null;
  kafka_lag: Record<string, number | null>;
}

export interface Transaction {
  event_id: string;
  revision: number;
  tx_hash: string;
  operation: Operation;
  amount_raw: string;
  block_timestamp: string;
  block_number: number;
  canonical: boolean;
  severity: Severity | null;
}

export interface Alert {
  alert_id: string;
  event_id: string;
  revision: number;
  severity: Exclude<Severity, 'NORMAL'>;
  raised_at: string;
  risk_score: number;
  operation: Operation;
  canonical: boolean;
}

export interface Proof {
  alert_id: string;
  chain_id: number;
  canonical: boolean;
  status: 'PENDING' | 'SUBMITTED' | 'CONFIRMED' | 'FAILED';
  original_tx_hash: string;
  original_block: number;
  anchor_tx_hash: string | null;
  anchor_block: number | null;
  anchor_orphaned_at: string | null;
  confirmed_at: string | null;
}
