import { get } from '../../api/client';
import type { Operation, Severity } from '../../api/types';
import type { FeatureValue } from '../investigation/model';

export type Candidate = 'global_iforest' | 'per_operation_iforest' | 'random_forest' | 'statistical_rule';
export type Level = 'elevated' | 'critical';
export type Scope = 'ALL' | Operation;
/** Threshold, then true negatives, false positives, false negatives, true positives. */
export type Point = [number, number, number, number, number];
export interface Report { schema_version: 1; generated_at: string; report_sha256: string; model_version: string }
export interface Metric {
  count: number; normal: number; anomalous: number; precision: number | null; recall: number | null; f1: number | null;
  pr_auc_average_precision: number | null; false_positive_rate: number | null; flag_rate: number; confusion_matrix: [[number, number], [number, number]];
}
export type Levels = Record<Level, Metric>;
export interface Cutoffs { elevated: number; critical: number; validation_normals: number }
type Parameters = Record<string, string | number | boolean>;
export interface ModelReport extends Report {
  model: {
    version: string; kind: Candidate; sha256: string; metadata_sha256: string; frozen_at: string; features: string[]; model_columns: number;
    parameters: Parameters; isolation_forest_parameters: Parameters; seed: number; leaves: number;
    preprocessing: Record<string, string>; training_medians: Record<string, number>; libraries: Record<string, string>;
    selection_rule: string; score_scale: string; thresholds: Record<Level, number>; calibration: Record<Operation, Cutoffs>;
    training_provenance: Record<string, string>; validation: Record<Candidate, Levels>;
  };
}
export interface Curve { distinct_scores: number; points: Point[] }
export interface ScopeResult extends Levels {
  roc_auc: number | null; curve: Curve | null; sweep: Point[]; histogram: Record<'0' | '1', number[]>;
}
export interface CandidateResult {
  result: ScopeResult; operations: Record<Operation, Levels>; scenarios: Record<string, Levels>;
  campaign_range: Record<Level, Record<string, [number, number]>>; recall_at_matched_fpr: Record<string, number>;
}
export interface Evaluation extends Report {
  scope: Scope; selected: Candidate; thresholds: Record<Level, number>; events: number; normal: number; anomalous: number; campaigns: number;
  test_sha256: string; results_sha256: string; models: Record<Candidate, CandidateResult>;
  original: {
    model_version: string; artifact_sha256: string; events: number; anomalous: number; campaigns: number;
    models: Record<'isolation_forest' | 'statistical_rule', Levels & { thresholds: Record<Level, number>; by_operation: Record<Operation, Metric> }>;
    normal_score_ranges: Record<Operation, Record<string, { count: number; risk_p05_p50_p95: number[]; elevated_flag_rate: number }>>;
    label_shuffle: Record<string, { observed: number; shuffle_mean: number; shuffle_p025_p975: number[] }>;
  };
}
export interface Dataset {
  key: string; name: string; experiment: 'ORIGINAL' | 'REVISED'; events: number; normal: number; anomalous: number; campaigns: number;
  warmup_events: number; wallets: number; seed: number; operations: Record<Operation, { events: number; anomalous: number }>;
  scenarios: Record<string, number>; context_missing: number; missing: Record<string, number>; sha256: string; labels_sha256: string;
}
export interface LiveCheck { id: string; dimension: string; title: string; passed: number; total: number; unit: string; source: string; note: string | null }
export interface Check extends LiveCheck { evidence: 'EXECUTED' | 'RECORDED'; checked_at: string }
export interface Datasets extends Report { datasets: Dataset[]; checks: Check[]; unavailable_checks: { dimension: string; title: string; reason: string }[] }
export interface Coverage extends Report {
  predictions: number; explained: number; not_explained: number; latest_scored_at: string | null; first_not_explained_at: string | null;
}
export interface Distribution { count: number; missing: number; true: number | null; quantiles: number[] | null; histogram: number[] | null }
export interface FeatureReport extends Report {
  feature: string; logarithmic: boolean; edges: number[] | null; groups: (Distribution & { split: string; operation: Scope; label: 0 | 1 | null })[];
}
export interface Explainability extends Report {
  importance: {
    baseline_average_precision: number; repeats: number; test_events: number;
    features: { feature: string; impurity: number; permutation_mean: number; permutation_min: number; permutation_max: number }[];
  };
  attribution: { backgrounds: Record<Operation, Background>; largest_additivity_error: number; events: number } | null;
}
export interface Background { events: number; mean_output: number }
export interface Explanation {
  schema_version: 1; event_id: string; revision: number; model_version: string; state: 'AVAILABLE' | 'NOT_COMPUTED'; generated_at: string;
  background: Background | null; raw_output: number | null; raw_cutoffs: Cutoffs | null;
  contributions: { feature: string; value: FeatureValue; contribution: number }[] | null;
}
export interface LiveQuality {
  schema_version: 1; measured_at: string; events: number; checks: LiveCheck[]; missing: Record<string, number>; context_missing: number; late_sessions: number;
  timings: { id: string; title: string; count: number; p50_ms: number | null; p95_ms: number | null; maximum_ms: number | null; note: string | null }[];
  labels_available: false;
}
export interface Comparison { feature: string; operation: Operation; live: Distribution; reference: Distribution; distance: number | null }
export interface Shift extends Report {
  measured_at: string; events: number; first_block_time: string | null; last_block_time: string | null; reference: 'validation';
  operations: Record<Operation, { events: number; severities: Partial<Record<Severity, number>>; scores: number[]; reference_scores: number[] }>;
  edges: Record<string, number[] | null>; logarithmic: string[]; comparisons: Comparison[];
  earlier: Record<Operation, { events: number; severities: Partial<Record<Severity, number>> }>; labels_available: false;
}

export const mlApi = {
  model: (signal: AbortSignal) => get<ModelReport>('ml/model', signal),
  evaluation: (scope: Scope) => (signal: AbortSignal) => get<Evaluation>(`ml/evaluation?scope=${scope}`, signal),
  datasets: (signal: AbortSignal) => get<Datasets>('ml/datasets', signal),
  feature: (name: string) => (signal: AbortSignal) => get<FeatureReport>(`ml/features?name=${encodeURIComponent(name)}`, signal),
  explainability: (signal: AbortSignal) => get<Explainability>('ml/explainability', signal),
  explanation: (id: string) => (signal: AbortSignal) => get<Explanation>(`ml/explanations/${encodeURIComponent(id)}`, signal),
  coverage: (signal: AbortSignal) => get<Coverage>('ml/coverage', signal),
  quality: (signal: AbortSignal) => get<LiveQuality>('ml/quality', signal),
  shift: (signal: AbortSignal) => get<Shift>('ml/shift', signal),
};
/** Static results change only when the report is rebuilt. */
export const STATIC = 60_000;
export const LIVE = 15_000;
