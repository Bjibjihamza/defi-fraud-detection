import { useMemo, useState } from 'react';
import { DataSection, Panel } from '../../components/Monitor';
import { useUrlFilters } from '../../components/SortableTable';
import { formatCount, operationLabels } from '../../lib/format';
import { scenarios } from '../lab/api';
import type { Scenario } from '../lab/api';
import { STATIC, mlApi } from './api';
import type { Candidate, CandidateResult, Evaluation as Data, Level, Metric, Scope } from './api';
import { Histogram, LineChart, Meter } from './charts';
import {
  ANOMALOUS, CANDIDATES, CANDIDATE_KEYS, LEVELS, NORMAL, OPERATIONS, SCOPES, choose, percent, pointAt, precisionRecall, rates, ratio, roc,
} from './model';
import { Provenance, Segments, Select, Table, useHash, useReport } from './parts';

const names = Object.fromEntries(CANDIDATE_KEYS.map((key) => [key, CANDIDATES[key].name])) as Record<Candidate, string>;
/** Without anomalous events these three metrics have no meaning, whatever a library returns. */
const defined = (metric: Metric, key: 'precision' | 'recall' | 'f1') => metric.anomalous ? metric[key] : null;

function Comparison({ data, level, model, onSelect }: { data: Data; level: Level; model: Candidate; onSelect: (model: Candidate) => void }) {
  return (
    <Panel id="ml-comparison" title={`Test results at ${LEVELS[level].toLowerCase()} ≥ ${data.thresholds[level]}`}
      subtitle={`${SCOPES[data.scope]} of the same independent test split. Average precision does not depend on the threshold.`}>
      <Table label="Model comparison" head={['Model', 'Average precision', 'Precision', 'Recall', 'F1', 'False positive rate']}>
        {CANDIDATE_KEYS.map((key) => {
          const metric = data.models[key].result[level];
          const { color, name } = CANDIDATES[key];
          return (
            <tr key={key} data-model={key} className={key === model ? 'is-selected' : undefined}>
              <td><button type="button" className="net-link" onClick={() => onSelect(key)}>{name}</button>{key === data.selected && <span className="table-meta">Deployed</span>}</td>
              <td data-metric="ap"><Meter value={metric.pr_auc_average_precision} color={color} text={ratio(metric.pr_auc_average_precision)} /></td>
              <td data-metric="precision"><Meter value={defined(metric, 'precision')} color={color} text={percent(defined(metric, 'precision'))} /></td>
              <td data-metric="recall"><Meter value={defined(metric, 'recall')} color={color} text={percent(defined(metric, 'recall'))} /></td>
              <td data-metric="f1"><Meter value={defined(metric, 'f1')} color={color} text={ratio(defined(metric, 'f1'))} /></td>
              <td data-metric="fpr"><Meter value={metric.false_positive_rate} color={color} text={percent(metric.false_positive_rate)} /></td>
            </tr>
          );
        })}
      </Table>
      {data.scope === 'LOAN_REPAID' && <div className="inv-body ml-after"><p className="inv-caution">The test split has no anomalous repayments. Only the false positive rate can be measured for repayments. Precision, recall, F1 and both curves are undefined.</p></div>}
    </Panel>
  );
}

const cells = {
  tn: ['True negatives', 'Normal events that were not flagged'], fp: ['False positives', 'Normal events that were flagged'],
  fn: ['False negatives', 'Anomalous events that were missed'], tp: ['True positives', 'Anomalous events that were flagged'],
} as const;
type Cell = keyof typeof cells;

function Matrix({ metric, title }: { metric: Metric; title: string }) {
  const [selected, setSelected] = useState<Cell>('tp');
  const [[tn, fp], [fn, tp]] = metric.confusion_matrix;
  const values = { tn, fp, fn, tp };
  const rows = { tn: metric.normal, fp: metric.normal, fn: metric.anomalous, tp: metric.anomalous };
  const share = rows[selected] ? values[selected] / rows[selected] : null;
  const cell = (key: Cell) => (
    <td><button type="button" data-cell={key} className={`is-${key}`} aria-pressed={selected === key} onClick={() => setSelected(key)}
      style={{ '--share': `${rows[key] ? 100 * values[key] / rows[key] : 0}%` } as React.CSSProperties}>
      <strong>{formatCount(values[key])}</strong><span>{cells[key][0]}</span></button></td>
  );
  return (
    <Panel id="ml-matrix" title="Confusion matrix" subtitle={title}>
      <div className="inv-body">
        <table className="ml-matrix" aria-label="Confusion matrix">
          <thead><tr><td /><th scope="col">Not flagged</th><th scope="col">Flagged</th></tr></thead>
          <tbody>
            <tr><th scope="row">Normal<small>{formatCount(metric.normal)}</small></th>{cell('tn')}{cell('fp')}</tr>
            <tr><th scope="row">Anomalous<small>{formatCount(metric.anomalous)}</small></th>{cell('fn')}{cell('tp')}</tr>
          </tbody>
        </table>
        <p className="inv-text" role="status">{cells[selected][1]}: <strong>{formatCount(values[selected])} of {formatCount(rows[selected])}</strong>{share !== null && ` (${percent(share)})`}.
          {metric.flag_rate > 0 && metric.anomalous > 0 && ` Of ${formatCount(fp + tp)} flagged events, ${formatCount(tp)} were anomalous.`}</p>
      </div>
    </Panel>
  );
}

function Curves({ data, level }: { data: Data; level: Level }) {
  const usable = CANDIDATE_KEYS.every((key) => data.models[key].result.curve);
  const metric = data.models[data.selected].result[level];
  const curves = useMemo(() => CANDIDATE_KEYS.map((key) => {
    const { result } = data.models[key];
    const point = result[level];
    return {
      key, ...CANDIDATES[key], pr: precisionRecall(result.curve?.points ?? []), roc: roc(result.curve?.points ?? []), auc: result.roc_auc,
      operating: [point.recall ?? 0, point.precision ?? 0, point.false_positive_rate ?? 0],
    };
  }), [data, level]);
  if (!usable) return null;
  const share = metric.anomalous / metric.count;
  return (
    <div className="ml-columns">
      <Panel id="ml-pr" title="Precision and recall" subtitle={`Dots show the ${level} threshold`}>
        <LineChart label="Precision-recall curves on the test split" x="Recall" y="Precision" step
          series={curves.map(({ pr, operating, ...item }) => ({ ...item, points: pr, mark: [operating[0], operating[1]] }))}
          baseline={{ name: `random ranking, equal to the ${percent(share, 1)} share of anomalous events`, from: [0, share], to: [1, share] }} />
      </Panel>
      <Panel id="ml-roc" title="ROC" subtitle={`Area: ${curves.map(({ name, auc }) => `${name} ${ratio(auc)}`).join(' · ')}`}>
        <LineChart label="ROC curves on the test split" x="False positive rate" y="Recall"
          series={curves.map(({ roc: points, operating, ...item }) => ({ ...item, points, mark: [operating[2], operating[0]] }))}
          baseline={{ name: 'random ranking', from: [0, 0], to: [1, 1] }} />
      </Panel>
    </div>
  );
}

function Threshold({ data, model, level }: { data: Data; model: Candidate; level: Level }) {
  const deployed = data.thresholds[level];
  const [threshold, setThreshold] = useState<number | null>(null);
  const value = threshold ?? deployed;
  const { sweep } = data.models[model].result;
  const point = pointAt(sweep, value);
  const now = rates(point);
  const anomalous = data.models[model].result[level].anomalous > 0;
  const series = useMemo(() => {
    const read = (key: 'precision' | 'recall' | 'falsePositiveRate') => sweep.flatMap((item) => {
      const found = rates(item)[key];
      return found === null ? [] : [[item[0], found] as [number, number]];
    });
    return [
      ...(sweep.some(([, , , fn, tp]) => fn + tp > 0) ? [
        { key: 'precision', name: 'Precision', color: '#1f9e78', dash: '7 4', points: read('precision') },
        { key: 'recall', name: 'Recall', color: '#5f8dfa', points: read('recall') },
      ] : []),
      { key: 'fpr', name: 'False positive rate', color: '#cf7f38', dash: '2 3', points: read('falsePositiveRate') },
    ];
  }, [sweep]);
  return (
    <Panel id="ml-threshold" title="Threshold exploration" subtitle={`${CANDIDATES[model].name}, recomputed test scores`}
      action={<span className="badge tone-chain">Offline analysis only</span>}>
      <div className="inv-body">
        <label className="ml-slider">Threshold to explore <b>{value}</b>
          <input type="range" min={0} max={100} step={0.5} value={value} onChange={(event) => setThreshold(Number(event.target.value))} /></label>
        <dl className="inv-facts" role="status">
          <div><dt>Precision</dt><dd data-explore="precision">{percent(anomalous ? now.precision : null)}</dd></div>
          <div><dt>Recall</dt><dd data-explore="recall">{percent(now.recall)}</dd></div>
          <div><dt>False positive rate</dt><dd data-explore="fpr">{percent(now.falsePositiveRate)}</dd></div>
          <div><dt>Flagged events</dt><dd data-explore="flagged">{formatCount(now.flagged)} of {formatCount(now.total)}</dd></div>
        </dl>
        <p className="net-note">The deployed thresholds stay at {data.thresholds.elevated} and {data.thresholds.critical}. Moving the slider changes no alert or prediction. Choosing a threshold from test results would make the test optimistic.
          {threshold !== null && threshold !== deployed && <> <button type="button" className="net-link" onClick={() => setThreshold(null)}>Return to {deployed}</button></>}</p>
      </div>
      <LineChart label="Precision, recall and false positive rate by threshold" x="Score threshold" y="Rate" xMax={100} format={(item) => item.toFixed(0)} series={series}
        verticals={[{ at: value, name: `Explored threshold ${value}` }]} />
    </Panel>
  );
}

const scoreEdges = Array.from({ length: 21 }, (_, index) => index * 5);
function Scores({ data, model }: { data: Data; model: Candidate }) {
  const { histogram, elevated } = data.models[model].result;
  return (
    <Panel id="ml-scores" title="Scores by true class" subtitle={`${CANDIDATES[model].name}. Vertical lines mark ${data.thresholds.elevated} and ${data.thresholds.critical}.`}>
      <Histogram label="Score distribution by true class" x="Score" edges={scoreEdges} open={false} marks={[{ at: data.thresholds.elevated, name: 'Elevated' }, { at: data.thresholds.critical, name: 'Critical' }]}
        groups={[{ name: 'Normal', color: NORMAL, counts: histogram[0], total: elevated.normal },
          ...(elevated.anomalous ? [{ name: 'Anomalous', color: ANOMALOUS, counts: histogram[1], total: elevated.anomalous }] : [])]} />
      <div className="inv-body ml-after"><p className="net-note">Calibration spreads normal scores almost evenly. Anomalous events left of 95 are the misses.</p></div>
    </Panel>
  );
}

function Breakdown({ result, campaigns, model, level }: { result: CandidateResult; campaigns: number; model: Candidate; level: Level }) {
  const range = result.campaign_range[level];
  const between = ([low, high]: [number, number]) => `${percent(low, 1)} to ${percent(high, 1)}`;
  return (
    <div className="ml-columns">
      <Panel id="ml-operations" title="By operation" subtitle={`${CANDIDATES[model].name}, ${level} threshold`}>
        <Table label="Results by operation" head={['Operation', 'Events', 'Anomalous', 'Precision', 'Recall', 'False positive rate']}>
          {OPERATIONS.map((operation) => {
            const metric = result.operations[operation][level];
            return <tr key={operation} data-operation={operation}><td>{operationLabels[operation]}</td><td>{formatCount(metric.count)}</td><td>{formatCount(metric.anomalous)}</td>
              <td>{percent(defined(metric, 'precision'))}</td><td>{percent(defined(metric, 'recall'))}</td><td>{percent(metric.false_positive_rate)}</td></tr>;
          })}
        </Table>
        <div className="inv-body ml-after"><p className="net-note">Range over the {campaigns} test campaigns: recall {between(range.recall)}, precision {between(range.precision)}, false positive rate {between(range.false_positive_rate)}.</p></div>
      </Panel>
      <Panel id="ml-scenarios" title="By scenario" subtitle={`Share of events flagged. ${CANDIDATES[model].name}, ${level} threshold`}>
        <Table label="Results by scenario" head={['Scenario', 'True class', 'Events', 'Flagged']}>
          {Object.entries(result.scenarios).map(([key, levels]) => {
            const metric = levels[level];
            return <tr key={key} data-scenario={key}><td>{scenarios[key as Scenario] ?? key}</td><td>{metric.anomalous ? 'Anomalous' : 'Normal'}</td><td>{formatCount(metric.count)}</td>
              <td><Meter value={metric.flag_rate} color={metric.anomalous ? ANOMALOUS : NORMAL} text={percent(metric.flag_rate)} /></td></tr>;
          })}
        </Table>
      </Panel>
    </div>
  );
}

function Original({ data, level }: { data: Data; level: Level }) {
  const { original } = data;
  const forest = original.models.isolation_forest;
  const range = original.normal_score_ranges;
  return (
    <Panel id="ml-original" title="Original experiment" subtitle={`A separate study with its own test split of ${formatCount(original.events)} events. Do not compare these numbers with the results above.`}
      action={<span className="badge tone-muted">Superseded</span>}>
      <Table label="Original experiment results" head={['Original model', 'Average precision', 'Precision', 'Recall', 'F1', 'False positive rate', 'TN / FP / FN / TP']}>
        {([['isolation_forest', 'Isolation Forest'], ['statistical_rule', 'Statistical baseline']] as const).map(([key, name]) => {
          const metric = original.models[key][level];
          return <tr key={key} data-original={key}><td>{name}</td><td>{ratio(metric.pr_auc_average_precision)}</td><td>{percent(metric.precision)}</td><td>{percent(metric.recall)}</td>
            <td>{ratio(metric.f1)}</td><td>{percent(metric.false_positive_rate)}</td><td>{metric.confusion_matrix.flat().map(formatCount).join(' / ')}</td></tr>;
        })}
      </Table>
      <div className="inv-body ml-after">
        <h3>Why the original Isolation Forest flagged {percent(forest.elevated.false_positive_rate)} of normal events as elevated</h3>
        <p className="inv-text">Payments, loan originations and repayments have different normal score ranges. The original study used one global score scale and one pooled threshold, {forest.thresholds.elevated.toFixed(2)}. Normal loan operations scored above it because of their type, not because of their behaviour.</p>
        <Table label="Normal events flagged by the original model" head={['Operation', 'Normal test events', 'Median score', 'Flagged as elevated']}>
          {OPERATIONS.map((operation) => {
            const item = range[operation].normal_original_test;
            return <tr key={operation}><td>{operationLabels[operation]}</td><td>{formatCount(item.count)}</td><td>{item.risk_p05_p50_p95[1].toFixed(2)}</td>
              <td><Meter value={item.elevated_flag_rate} color={ANOMALOUS} text={percent(item.elevated_flag_rate)} /></td></tr>;
          })}
        </Table>
        <p className="inv-text">The revised study added labelled training data and a new test split, compared four candidates on that split, and calibrated each score within its operation.</p>
      </div>
    </Panel>
  );
}

export function Evaluation() {
  const [params, change] = useUrlFilters();
  const level = choose(LEVELS, params.get('level'), 'elevated');
  const scope = choose(SCOPES, params.get('scope'), 'ALL');
  const model = choose(names, params.get('model'), 'random_forest');
  const read = useMemo(() => mlApi.evaluation(scope), [scope]);
  const resource = useReport(read, STATIC);
  const set = (key: string) => (value: string) => change((next) => { next.set(key, value); });
  useHash(Boolean(resource.data));
  return (
    <>
      <div className="panel ml-controls">
        <Segments<Level> label="Threshold level" options={LEVELS} value={level} onChange={set('level')} />
        <Select<Scope> label="Operations" options={SCOPES} value={scope} onChange={set('scope')} />
        <Select<Candidate> label="Model in detail" options={names} value={model} onChange={set('model')} />
      </div>
      <DataSection resource={resource} label="evaluation results">{(data) => {
        const metric = data.models[model].result[level];
        return (
          <>
            <p className="ml-sample" role="status"><strong>{formatCount(metric.count)} test events</strong> · {formatCount(metric.normal)} normal · {formatCount(metric.anomalous)} anomalous ({percent(metric.anomalous / metric.count, 1)}) · {data.campaigns} campaigns · synthetic data</p>
            <Comparison data={data} level={level} model={model} onSelect={set('model')} />
            <Curves data={data} level={level} />
            <div className="ml-columns"><Matrix metric={metric} title={`${CANDIDATES[model].name}, score ≥ ${data.thresholds[level]}`} /><Scores data={data} model={model} /></div>
            <Threshold key={`${model}${level}${scope}`} data={data} model={model} level={level} />
            <Breakdown result={data.models[model]} campaigns={data.campaigns} model={model} level={level} />
            <Original data={data} level={level} />
            <Provenance report={data}><span>Raw test scores were not kept in Phase 4. The unchanged frozen models scored the same test split again, and every recorded metric matched.</span></Provenance>
          </>
        );
      }}</DataSection>
    </>
  );
}
