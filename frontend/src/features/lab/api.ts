import { get } from '../../api/client';
import type { Operation, Page, Severity, Transaction } from '../../api/types';

export const scenarios = {
  S1: 'Normal payments',
  S2: 'Unusually high payments',
  S3: 'Payment bursts',
  S4: 'New recipients',
  S5: 'Normal loan lifecycle',
  S6: 'Unusual loan activity',
} as const;
export type Scenario = keyof typeof scenarios;

interface Wallet {
  id: string;
  address: string;
  role: 'actor' | 'recipient';
  token_balance_raw: string;
  eth_balance_wei: string;
  allowance_raw: string;
}

export interface Wallets {
  schema_version: 1;
  chain_id: number;
  block_number: number;
  token_decimals: number;
  token_symbol: string;
  loan_limit_raw: string;
  pool_balance_raw: string;
  wallets: Wallet[];
  contracts: { name: string; address: string }[];
}

export interface WalletDetail {
  schema_version: 1;
  block_number: number;
  loans: { loan_id: string; principal_raw: string; outstanding_raw: string }[];
  transactions: Transaction[];
  total: number;
  limit: number;
  offset: number;
}

export interface ManualRequest {
  kind: 'manual';
  operation: Operation;
  actor: string;
  recipient?: string;
  amount: string;
  loan_id?: string;
}

export interface CampaignRequest {
  kind: 'campaign';
  scenarios: Scenario[];
  count: number;
  seed: number;
  pace_percent: number;
  delay_ms: number;
}

export type LabRequest = ManualRequest | CampaignRequest;
type RunStatus = 'QUEUED' | 'RUNNING' | 'SUCCEEDED' | 'FAILED';
type StepStatus = 'PREPARING' | 'SUBMITTED' | 'MINED' | 'FAILED' | 'INCOMPLETE';
type StageStatus = 'COMPLETE' | 'PENDING' | 'FAILED' | 'INCOMPLETE' | 'NOT_APPLICABLE';
type Stage = 'submitted' | 'mined' | 'collected' | 'correlated' | 'features' | 'prediction' | 'alert' | 'proof';

export interface RunSummary {
  schema_version: 1;
  run_id: string;
  request: LabRequest;
  status: RunStatus;
  planned_transactions: number;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  error: string | null;
}

export interface LabStep {
  position: number;
  operation: Operation;
  actor: string;
  recipient: string | null;
  amount_raw: string;
  loan_id: string | null;
  state: StepStatus;
  error: string | null;
  tx_hash: string | null;
  block_number: number | null;
  block_timestamp: string | null;
  event_id: string | null;
  canonical: boolean | null;
  revision: number | null;
  prediction: {
    risk_score: number; severity: Severity; model_version: string;
    elevated_threshold: number; critical_threshold: number;
  } | null;
  alert: { alert_id: string; severity: Exclude<Severity, 'NORMAL'> } | null;
  proof: {
    status: 'PENDING' | 'SUBMITTED' | 'CONFIRMED' | 'FAILED';
    anchor_tx_hash: string | null; anchor_block: number | null;
    submitted_at: string | null; confirmed_at: string | null;
  } | null;
  stages: Record<Stage, { state: StageStatus; at: string | null }>;
}

export interface Run extends RunSummary {
  steps: LabStep[];
  successful: number;
  failed: number;
  incomplete: number;
  skipped: number;
}

export const labApi = {
  wallets: (signal: AbortSignal) => get<Wallets>('lab/wallets', signal),
  wallet: (address: string, offset: number, signal: AbortSignal) =>
    get<WalletDetail>(`lab/wallets/${address}?offset=${offset}`, signal),
  runs: (signal: AbortSignal) => get<Page<RunSummary>>('lab/runs', signal),
  run: (id: string, signal: AbortSignal) => get<Run>(`lab/runs/${id}`, signal),
  submit: (request: LabRequest, key: string) =>
    get<Run>('lab/runs', new AbortController().signal, false, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'Idempotency-Key': key },
      body: JSON.stringify(request),
    }),
};
