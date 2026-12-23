import { useCallback, useEffect, useRef, useState } from 'react';
import { ApiError, get } from '../../api/client';
import type { Operation, Page, Severity, Transaction } from '../../api/types';
import { sha256 } from './integrity';

export type AnchorState = 'PENDING' | 'SUBMITTED' | 'CONFIRMED' | 'FAILED' | 'CONFLICT' | 'ANCHOR_ORPHANED';
export interface ProofRecord {
  alert_id: string; event_id: string; revision: number; canonical: boolean; original_tx_hash: string;
  operation: Operation; amount_raw: string; risk_score: number; severity: Exclude<Severity, 'NORMAL'>;
  state: AnchorState; retryable: boolean; digest: string | null; anchor_tx_hash: string | null;
  anchor_block: number | null; gas_used: number | null; requested_at: string; confirmed_at: string | null;
}
export interface ProofRecords extends Page<ProofRecord> { token_decimals: number }
export interface Statistics {
  count: number; minimum: number | null; median: number | null; mean: number | null; maximum: number | null;
}
export interface Sample {
  alert_id: string; confirmed_at: string; gas_used: number;
  alert_to_confirmation_ms: number; submission_to_receipt_ms: number;
}
export interface Summary {
  schema_version: 1; chain_id: number; registry_address: string | null; total: number;
  states: Partial<Record<AnchorState, number>>; canonical: number; historical: number;
  mined_anchor_attempts: number; total_gas: number; gas_used: Statistics; alert_to_confirmation_ms: Statistics;
  submission_to_receipt_ms: Statistics; submission_to_confirmation_ms: Statistics; samples: Sample[];
}
export interface ProofDetail {
  schema_version: 1; proof: ProofRecord;
  transaction: Transaction & {
    chain_id: number; log_index: number; tx_index: number; block_hash: string; actor: string;
    recipient: string | null; contract_address: string; loan_id: string | null;
  };
  labels: Record<string, string>; token_decimals: number; chain_id: number; model_version: string;
  elevated_threshold: number; critical_threshold: number; retracted_at: string | null; hash_algorithm: 'SHA-256';
  registry_address: string | null; required_confirmations: number; issuer: string | null;
  anchor_block_hash: string | null; effective_gas_price: string | null; gas_cost_wei: string | null;
  attempt_count: number; last_error: string | null;
  evidence: { available: boolean; size: number | null; file_name: string | null; recorded_at: string | null };
  raised_at: string; requested_at: string; submitted_at: string | null; receipt_observed_at: string | null;
  confirmed_at: string | null; anchor_orphaned_at: string | null;
}
export interface LiveProof {
  schema_version: 1; chain_id: number; latest_block: number; registry_address: string;
  registry: { digest: string; event_digest: string; issuer: string; digest_matches_record: boolean; event_matches_record: boolean } | null;
  receipt: {
    status: 'SUCCESS' | 'REVERTED'; block_number: number; block_hash: string; matches_record: boolean;
    additional_confirmations: number; gas_used: number; effective_gas_price: string; gas_cost_wei: string;
    sender: string; contract_address: string | null;
  } | null;
}

const STATUSES = ['VERIFIED', 'MISMATCH', 'PENDING', 'MISSING', 'UNAVAILABLE'] as const;
export interface VerifierResult {
  schema_version: 1; status: typeof STATUSES[number]; alert_id: string; file_digest: string;
  registry_digest: string | null; event_digest: string | null; issuer: string | null;
  anchor_tx_hash: string | null; anchor_block: number | null; additional_confirmations: number | null; reason: string | null;
}
export type Bytes = Uint8Array<ArrayBuffer>;

async function request(path: string, signal: AbortSignal, init: RequestInit = {}) {
  try {
    return await fetch(`/api/${path}`, { ...init, cache: 'no-store', signal: AbortSignal.any([signal, AbortSignal.timeout(12_000)]) });
  } catch {
    throw new ApiError('The monitoring API could not be reached.');
  }
}

async function failure(response: Response) {
  const body = await response.json().catch(() => null) as { detail?: unknown } | null;
  return new ApiError(response.status === 413 ? 'The file is larger than the 64 KiB limit.'
    : typeof body?.detail === 'string' ? body.detail : `The monitoring API returned HTTP ${response.status}.`);
}

export const auditApi = {
  summary: (signal: AbortSignal) => get<Summary>('audit/summary', signal),
  proofs: (query: string, signal: AbortSignal) => get<ProofRecords>(`audit/proofs?${query}`, signal),
  detail: (id: string, signal: AbortSignal) => get<ProofDetail>(`audit/proofs/${id}`, signal),
  chain: (id: string, signal: AbortSignal) => get<LiveProof>(`audit/proofs/${id}/chain`, signal),
  async evidence(id: string, signal: AbortSignal): Promise<Bytes> {
    const response = await request(`audit/proofs/${id}/evidence`, signal);
    if (!response.ok) throw await failure(response);
    return new Uint8Array(await response.arrayBuffer());
  },
  /** Only a well-formed verifier answer counts. An unreachable registry arrives as HTTP 503. */
  async verify(id: string, bytes: Bytes, signal: AbortSignal): Promise<VerifierResult> {
    const response = await request(`proofs/${id}/verify`, signal, {
      method: 'POST', body: bytes, headers: { 'Content-Type': 'application/octet-stream' },
    });
    if (!response.ok && response.status !== 503) throw await failure(response);
    const body = await response.clone().json().catch(() => null) as VerifierResult | null;
    if (body?.schema_version !== 1 || body.alert_id !== id || !STATUSES.includes(body.status)
      || (response.ok === (body.status === 'UNAVAILABLE'))) throw await failure(response);
    return body;
  },
};

/** Loads the exact stored bytes once. */
export function useEvidence(id: string | null) {
  const [attempt, setAttempt] = useState(0);
  const [state, setState] = useState<{ id?: string; bytes?: Bytes; error?: string }>({});
  useEffect(() => {
    if (!id) return;
    const controller = new AbortController();
    setState({ id });
    auditApi.evidence(id, controller.signal).then(
      (bytes) => { if (!controller.signal.aborted) setState({ id, bytes }); },
      (error: Error) => { if (!controller.signal.aborted) setState({ id, error: error.message }); },
    );
    return () => controller.abort();
  }, [id, attempt]);
  const current = state.id === id ? state : {};
  return { bytes: current.bytes, error: current.error, reload: () => setAttempt(attempt + 1) };
}

/** Digest calculated by this browser, never taken from a stored record. */
export function useDigest(bytes: Bytes | undefined) {
  const [state, setState] = useState<{ bytes?: Bytes; digest?: string; error?: string }>({});
  useEffect(() => {
    if (!bytes) return;
    let active = true;
    sha256(bytes).then(
      (digest) => { if (active) setState({ bytes, digest }); },
      (error: Error) => { if (active) setState({ bytes, error: error.message }); },
    );
    return () => { active = false; };
  }, [bytes]);
  return state.bytes === bytes ? { digest: state.digest, error: state.error } : {};
}

export interface Verification { source: string; at: string; size: number; result?: VerifierResult; error?: string }

/** One live check at a time. Clearing also discards an answer that is still on its way. */
export function useVerification(id: string | null) {
  const [outcome, setOutcome] = useState<Verification | null>(null);
  const [running, setRunning] = useState(false);
  const controller = useRef<AbortController | null>(null);
  const clear = useCallback(() => {
    controller.current?.abort();
    setOutcome(null);
    setRunning(false);
  }, []);
  useEffect(() => clear, [id, clear]);

  async function verify(bytes: Bytes, source: string) {
    if (!id) return;
    clear();
    const own = new AbortController();
    controller.current = own;
    setRunning(true);
    const base = { source, size: bytes.length };
    let next: Verification;
    try {
      const result = await auditApi.verify(id, bytes, own.signal);
      // Both sides must have hashed the same bytes before any result may be shown.
      const local = await sha256(bytes).catch(() => result.file_digest);
      if (local !== result.file_digest) throw new ApiError('The server hashed different bytes than this browser.');
      next = { ...base, result, at: new Date().toISOString() };
    } catch (error) {
      next = { ...base, error: error instanceof Error ? error.message : 'Verification failed.', at: new Date().toISOString() };
    }
    if (own.signal.aborted) return;
    setOutcome(next);
    setRunning(false);
  }
  return { outcome, running, verify, clear };
}
