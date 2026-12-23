import { useMemo } from 'react';
import { CopyHash, DataSection, Panel } from '../../components/Monitor';
import { useUrlFilters } from '../../components/SortableTable';
import { exactTime, formatCount, formatDuration, operationLabels } from '../../lib/format';
import { FEATURE_GROUPS } from '../investigation/model';
import { scenarios } from '../lab/api';
import type { Scenario } from '../lab/api';
import { useLabResource } from '../lab/useLab';
import { LIVE, STATIC, mlApi } from './api';
import type { Dataset, Datasets, FeatureReport, LiveQuality, Scope } from './api';
import { Histogram, Meter, Quantiles } from './charts';
import { ANOMALOUS, FEATURE_FACTS, NORMAL, OPERATIONS, PLOTTED, SCOPES, choose, percent, present, prevalence } from './model';
import { CheckList, Provenance, Segments, Select, Table, useHash, useReport } from './parts';

const definitions = Object.fromEntries(FEATURE_GROUPS.flatMap(({ features }) => features).map((item) => [item.key, item]));
const colors = ['#5f8dfa', '#cf7f38', '#1f9e78'];

function DatasetTable({ items, label }: { items: Dataset[]; label: string }) {
  return (
    <Table label={label} head={['Split', 'Events', 'Normal', 'Anomalous', 'Payments / issued / repaid', 'Campaigns', 'Wallets', 'Seed', 'SHA-256']}>
      {items.map((item) => (
        <tr key={item.key} data-dataset={item.key}>
          <td><strong>{item.name}</strong></td><td>{formatCount(item.events)}</td><td>{formatCount(item.normal)}</td>
          <td>{formatCount(item.anomalous)}<span className="table-meta">{percent(prevalence(item), 1)}</span></td>
          <td>{OPERATIONS.map((operation) => formatCount(item.operations[operation].events)).join(' / ')}</td>
          <td>{item.campaigns}<span className="table-meta">+ {formatCount(item.warmup_events)} warm-up events</span></td>
          <td>{formatCount(item.wallets)}</td><td>{item.seed}</td><td><CopyHash value={item.sha256} label={`${item.name} checksum`} /></td>
        </tr>
      ))}
    </Table>
  );
}

function DatasetPanels({ data }: { data: Datasets }) {
  const revised = data.datasets.filter(({ experiment }) => experiment === 'REVISED');
  const keys = Object.keys(scenarios) as Scenario[];
  return (
    <>
      <Panel id="ml-datasets" title="Revised study datasets" subtitle="Used by the deployed model. Synthetic events with known scenarios, stored apart from the labels.">
        <DatasetTable items={revised} label="Revised datasets" />
        <div className="inv-body ml-after"><details><summary>Events by scenario</summary>
          <Table label="Events by scenario" head={['Scenario', 'Class', ...revised.map(({ name }) => name)]}>
            {keys.map((key) => <tr key={key}><td>{scenarios[key]}</td><td>{key === 'S1' || key === 'S5' ? 'Normal' : 'Anomalous'}</td>{revised.map((item) => <td key={item.key}>{formatCount(item.scenarios[key] ?? 0)}</td>)}</tr>)}
          </Table></details>
          <p className="inv-caution">No split contains an anomalous repayment, so the ability to detect one has never been measured.</p></div>
      </Panel>
      <Panel id="ml-original-data" title="Original study datasets" subtitle="A separate experiment. Its normal training events were reused to fit the Isolation Forests and the statistical baseline of the revised study.">
        <DatasetTable items={data.datasets.filter(({ experiment }) => experiment === 'ORIGINAL')} label="Original datasets" />
      </Panel>
    </>
  );
}

const DIMENSIONS: Record<string, string> = {
  Completeness: 'Required values are present', Validity: 'Values follow the schema', Uniqueness: 'Nothing is counted twice',
  Consistency: 'Stored values can be derived again', Reproducibility: 'Files and results can be repeated',
};

function Dimensions({ data, live }: { data?: Datasets; live?: LiveQuality }) {
  return (
    <div className="ml-dimensions">{Object.entries(DIMENSIONS).map(([dimension, text]) => {
      const offline = data?.checks.filter((check) => check.dimension === dimension) ?? [];
      const running = live?.checks.filter((check) => check.dimension === dimension) ?? [];
      return (
        <Panel key={dimension} id={`ml-${dimension.toLowerCase()}`} title={dimension} subtitle={text}>
          <div className="inv-body">
            {offline.length > 0 && <><h3>Synthetic datasets and model files</h3><CheckList checks={offline} /></>}
            {data?.unavailable_checks.filter((check) => check.dimension === dimension).map((check) => <p key={check.title} className="net-note" data-unavailable>Not available: {check.title}. {check.reason}</p>)}
            {running.length > 0 && <><h3>Live records</h3><CheckList checks={running} live={live!.measured_at} /></>}
            {!running.length && live && <p className="net-note">Not applicable to live records.</p>}
          </div>
        </Panel>
      );
    })}</div>
  );
}

function Missing({ data, live }: { data?: Datasets; live?: LiveQuality }) {
  const columns = [
    ...(data?.datasets.map(({ key, name, experiment, events, missing, context_missing }) => ({ key, name: `${experiment === 'ORIGINAL' ? 'Original' : 'Revised'} ${name.toLowerCase()}`, events, missing, context: context_missing, labels: 'Present' })) ?? []),
    ...(live ? [{ key: 'live', name: 'Live', events: live.events, missing: live.missing, context: live.context_missing, labels: 'Absent by design' }] : []),
  ];
  const names = Object.keys(FEATURE_FACTS).filter((name) => columns.some(({ missing }) => missing[name]));
  return (
    <Panel id="ml-missing" title="Missing values" subtitle="Only inputs with at least one missing value are listed. The other inputs are complete.">
      <Table label="Missing values" head={['Value', ...columns.map(({ name, events }) => <>{name}<span className="table-meta">{formatCount(events)} events</span></>)]}>
        {names.map((name) => <tr key={name} data-missing={name}><td>{definitions[name]?.label}</td>{columns.map(({ key, missing, events }) => <td key={key}>{formatCount(missing[name] ?? 0)}<span className="table-meta">{percent((missing[name] ?? 0) / events, 1)}</span></td>)}</tr>)}
        <tr data-missing="context"><td>Session context</td>{columns.map(({ key, context, events }) => <td key={key}>{formatCount(context)}<span className="table-meta">{percent(context / events, 1)}</span></td>)}</tr>
        <tr><td>Labels</td>{columns.map(({ key, labels }) => <td key={key}>{labels}</td>)}</tr>
      </Table>
      <div className="inv-body ml-after"><p className="net-note">Missing averages and time gaps mean that a wallet had no earlier operation, which is expected. Session context is not a model input. Live events have no labels because nobody has determined which are anomalous.</p>
        <p className="net-note">No training event lacks the time since the previous operation. For a wallet’s first live operation the model therefore receives the training median without knowing that the value was missing.</p></div>
    </Panel>
  );
}

function Leakage({ data }: { data: Datasets }) {
  const checks = data.checks.filter(({ id, dimension }) => dimension === 'Separation' || id === 'point_in_time');
  return (
    <Panel id="ml-leakage" title="Data leakage controls" subtitle="Whether information about the test events or the future could have reached the model">
      <div className="inv-body"><CheckList checks={checks} />
        <p className="inv-text">Order of use: the model was fitted on training campaigns, selected and calibrated on validation campaigns, frozen by checksum, and only then scored on the test campaigns.</p>
        <p className="net-note">The recomputation of all {formatCount(checks.find(({ id }) => id === 'point_in_time')?.total)} feature vectors is a recorded Phase 4 result. It was not repeated here.</p></div>
    </Panel>
  );
}

function Timeliness({ live }: { live: LiveQuality }) {
  const read = (value: number | null) => value === null ? '—' : value >= 7_200_000 ? `${(value / 3_600_000).toLocaleString('en-US', { maximumFractionDigits: 1 })} h` : value >= 60_000 ? `${(value / 60_000).toLocaleString('en-US', { maximumFractionDigits: 1 })} min` : formatDuration(value);
  return (
    <Panel id="ml-timeliness" title="Timeliness" subtitle={`Recorded wall-clock times of ${formatCount(live.events)} live events. Block time is not used because the simulator controls it.`}>
      <Table label="Live timing" head={['Interval', 'Events', 'Median', '95th percentile', 'Longest', 'Note']}>
        {live.timings.map((item) => <tr key={item.id} data-timing={item.id}><td>{item.title}</td><td>{formatCount(item.count)}</td><td>{read(item.p50_ms)}</td><td>{read(item.p95_ms)}</td><td>{read(item.maximum_ms)}</td><td className="ml-wrap">{item.note}</td></tr>)}
      </Table>
      <div className="inv-body ml-after"><p className="net-note">{formatCount(live.late_sessions)} session{live.late_sessions === 1 ? '' : 's'} arrived after the deadline. Late sessions are stored, but the features and the “context missing” mark stay as they were when the event was scored.</p></div>
    </Panel>
  );
}

function Distribution({ data, split, operation, by }: { data: FeatureReport; split: string; operation: Scope; by: 'class' | 'operation' }) {
  const find = (scope: Scope, label: 0 | 1 | null) => data.groups.find((group) => group.split === split && group.operation === scope && group.label === label);
  const groups = (by === 'class'
    ? [{ name: 'Normal', color: NORMAL, group: find(operation, 0) }, { name: 'Anomalous', color: ANOMALOUS, group: find(operation, 1) }]
    : OPERATIONS.map((key, index) => ({ name: operationLabels[key], color: colors[index], group: find(key, null) }))
  ).flatMap(({ group, ...item }) => group ? [{ ...item, group }] : []);
  const { label } = definitions[data.feature];
  const { unit } = FEATURE_FACTS[data.feature];
  if (!data.edges) {
    return <Table label={`${label} by group`} head={['Group', 'Events', 'Yes']}>{groups.map(({ name, group }) => (
      <tr key={name}><td>{name}</td><td>{formatCount(group.count)}</td><td><Meter value={(group.true ?? 0) / group.count} text={`${percent((group.true ?? 0) / group.count)} (${formatCount(group.true)})`} /></td></tr>
    ))}</Table>;
  }
  return (
    <div className="ml-columns ml-inner">
      <Histogram label={`${label} distribution`} x={`${label}, ${unit}${data.logarithmic ? ', logarithmic bins' : ''}`} edges={data.edges}
        groups={groups.map(({ name, color, group }) => ({ name, color, counts: group.histogram ?? [], total: present(group) }))} />
      <Quantiles label={`${label} quantiles`} logarithmic={data.logarithmic} unit={unit}
        rows={groups.map(({ name, color, group }) => ({ name, color, count: present(group), values: group.quantiles }))} />
    </div>
  );
}

const featureNames = Object.fromEntries(PLOTTED.map((key) => [key, definitions[key].label]));
function Features({ datasets }: { datasets: Datasets }) {
  const [params, change] = useUrlFilters();
  const splits = Object.fromEntries(datasets.datasets.map(({ key, name, experiment }) => [key, `${experiment === 'ORIGINAL' ? 'Original' : 'Revised'}: ${name}`]));
  const name = choose<string>(featureNames, params.get('feature'), 'time_since_last_tx');
  const split = choose<string>(splits, params.get('split'), 'supervised');
  const operation = choose(SCOPES, params.get('scope'), 'ALL');
  const by = params.get('by') === 'operation' ? 'operation' : 'class';
  const read = useMemo(() => mlApi.feature(name), [name]);
  const resource = useReport(read, STATIC);
  const set = (key: string) => (value: string) => change((next) => { next.set(key, value); });
  return (
    <Panel id="ml-features" title="Model inputs" subtitle="The 11 features, in the order of the training schema. Select one to see its distribution.">
      <Table label="Feature schema" head={['Feature', 'Meaning', 'Type and unit', 'When missing', 'Applies to']} className="ml-schema">
        {['amount', 'tx_count_1min', 'tx_count_1h', 'avg_amount', 'amount_ratio', 'unique_recipients', 'new_recipient', 'time_since_last_tx', 'active_loans', 'operation_type', 'history_missing'].map((key) => {
          const { type, unit, missing, applies } = FEATURE_FACTS[key];
          return <tr key={key} data-feature={key} className={key === name ? 'is-selected' : undefined}>
            <td>{key === 'operation_type' ? <strong>{definitions[key].label}</strong> : <button type="button" className="net-link" onClick={() => set('feature')(key)}>{definitions[key].label}</button>}<code>{key}</code></td>
            <td>{definitions[key].meaning}</td><td>{type}{unit !== 'None' && `, ${unit}`}</td><td>{missing}</td><td>{applies}</td></tr>;
        })}
      </Table>
      <div className="ml-controls">
        <Select label="Feature" options={featureNames} value={name} onChange={set('feature')} />
        <Select label="Split" options={splits} value={split} onChange={set('split')} />
        <Segments label="Compare by" options={{ class: 'By class', operation: 'By operation' }} value={by} onChange={set('by')} />
        {by === 'class' && <Select<Scope> label="Operations" options={SCOPES} value={operation} onChange={set('scope')} />}
      </div>
      <DataSection resource={resource} label="feature distribution">{(data) => <Distribution data={data} split={split} operation={operation} by={by} />}</DataSection>
      <div className="inv-body ml-after"><p className="net-note">Aggregated synthetic data. Individual dataset records are not served.</p></div>
    </Panel>
  );
}

export function Quality() {
  const datasets = useReport(mlApi.datasets, STATIC);
  const live = useLabResource(mlApi.quality, LIVE);
  useHash(Boolean((datasets.data || datasets.error) && (live.data || live.error)));
  return (
    <>
      <DataSection resource={datasets} label="datasets">{(data) => <DatasetPanels data={data} />}</DataSection>
      {live.error && <DataSection resource={live} label="live quality">{() => null}</DataSection>}
      {(datasets.data || live.data) && <><Dimensions data={datasets.data} live={live.data} /><Missing data={datasets.data} live={live.data} /></>}
      {datasets.data && <Leakage data={datasets.data} />}
      {live.data && <Timeliness live={live.data} />}
      {datasets.data && <><Features datasets={datasets.data} /><Provenance report={datasets.data}>{live.data && <span>Live records read {exactTime(live.data.measured_at)}</span>}</Provenance></>}
    </>
  );
}
