import { DataSection, EmptyState, Panel } from '../../components/Monitor';
import { useUrlFilters } from '../../components/SortableTable';
import { Link, useLocation } from 'react-router-dom';
import { exactTime, formatCount, operationLabels } from '../../lib/format';
import { here } from '../../lib/navigation';
import { FEATURE_GROUPS } from '../investigation/model';
import type { Operation, Severity } from '../../api/types';
import { LIVE, STATIC, mlApi } from './api';
import type { Comparison, Datasets, ModelReport, Shift as Data } from './api';
import { Histogram, Meter, Quantiles } from './charts';
import { FEATURE_FACTS, LIVE_COLOR, NORMAL, OPERATIONS, PLOTTED, SCOPES, choose, percent, present, ratio, short } from './model';
import { Provenance, Segments, Table, useHash, useReport } from './parts';

const names = Object.fromEntries(FEATURE_GROUPS.flatMap(({ features }) => features).map(({ key, label }) => [key, label]));
const operationOptions = Object.fromEntries(OPERATIONS.map((key) => [key, SCOPES[key]])) as Record<Operation, string>;
const severities: [Severity, string, string][] = [['NORMAL', 'Normal', '#51d5a2'], ['ELEVATED', 'Elevated', '#f1ba68'], ['CRITICAL', 'Critical', '#f07788']];
const median = (item: Comparison['live'] | undefined) => item?.quantiles ? short(item.quantiles[2]) : 'not available';

function Repayments({ data, model }: { data: Data; model?: ModelReport }) {
  const { events, severities: found } = data.operations.LOAN_REPAID;
  const flagged = (found.CRITICAL ?? 0) + (found.ELEVATED ?? 0);
  const gap = data.comparisons.find(({ feature, operation }) => feature === 'time_since_last_tx' && operation === 'LOAN_REPAID');
  const minute = data.comparisons.find(({ feature, operation }) => feature === 'tx_count_1min' && operation === 'LOAN_REPAID');
  const earlier = data.earlier.LOAN_REPAID;
  const location = useLocation();
  return (
    <Panel id="ml-repayments" title="Known limitation: live repayments" className="ml-warning" subtitle={`${formatCount(events)} live repayments scored so far`}>
      <div className="inv-body">
        {events ? <p className="ml-headline"><strong>{formatCount(flagged)} of {formatCount(events)}</strong> live repayments were flagged: {formatCount(found.CRITICAL ?? 0)} critical, {formatCount(found.ELEVATED ?? 0)} elevated.</p>
          : <p className="ml-headline">No live repayment has been scored.</p>}
        <ul className="ml-points">
          <li><strong>No anomalous example exists.</strong> Every repayment in the training, validation and test data is normal. Recall for anomalous repayments is unmeasured.</li>
          <li><strong>Live timing differs.</strong> The median gap since the wallet’s previous operation is {median(gap?.live)} seconds live and {median(gap?.reference)} seconds for the {formatCount(gap?.reference.count)} normal repayments of the synthetic validation split. Phase 4 reported 526 seconds, which is the median of the 1,335 repayments of the test split. The median number of operations in the last minute is {median(minute?.live)} live and {median(minute?.reference)} in the validation split.</li>
          <li><strong>The critical cutoff is low.</strong> A repayment is critical above a raw output of {model ? model.model.calibration.LOAN_REPAID.critical.toFixed(3) : 'an unavailable value'}, so moderate differences reach the top of the ranking.</li>
        </ul>
        <p className="inv-text">These differences may explain the many repayment alerts. They do not show that the repayments were fraudulent, and they do not show that every alert was wrong. Phase 4 already recorded this pattern for the first {formatCount(OPERATIONS.reduce((sum, key) => sum + data.earlier[key].events, 0))} live events, which are included here: {formatCount(earlier.events)} repayments, {formatCount(earlier.severities.CRITICAL ?? 0)} critical and {formatCount(earlier.severities.ELEVATED ?? 0)} elevated.</p>
        <p className="ml-links"><Link className="button" to="/investigation?operation=LOAN_REPAID" state={here(location)}>Investigate live repayments</Link></p>
      </div>
    </Panel>
  );
}

function Rates({ data }: { data: Data }) {
  return (
    <Panel id="ml-rates" title="How live events were classified" subtitle="Counts of stored predictions, not measures of accuracy">
      <Table label="Live classification" head={['Operation', 'Events', ...severities.map(([, name]) => name)]}>
        {OPERATIONS.map((operation) => {
          const { events, severities: found } = data.operations[operation];
          return <tr key={operation} data-operation={operation}><td>{operationLabels[operation]}</td><td>{formatCount(events)}</td>
            {severities.map(([key, , color]) => <td key={key} data-severity={key}><Meter value={events ? (found[key] ?? 0) / events : null} color={color} text={events ? `${formatCount(found[key] ?? 0)} (${percent((found[key] ?? 0) / events, 1)})` : '—'} /></td>)}</tr>;
        })}
      </Table>
      <div className="inv-body ml-after">
        <p className="inv-text"><strong>Measurable:</strong> how often live events are flagged and how their inputs differ. <strong>Not measurable:</strong> live accuracy, precision, recall or false positive rate, because live events have no reliable labels. The model remains experimental.</p>
      </div>
    </Panel>
  );
}

function Mix({ data, datasets }: { data: Data; datasets: Datasets }) {
  const reference = datasets.datasets.find(({ key }) => key === data.reference);
  if (!reference) return null;
  return (
    <Panel id="ml-mix" title="Operation mix" subtitle="Share of each operation">
      <Table label="Operation mix" head={['Operation', `Synthetic validation, ${formatCount(reference.events)} events`, `Live, ${formatCount(data.events)} events`]}>
        {OPERATIONS.map((operation) => {
          const [synthetic, live] = [reference.operations[operation].events / reference.events, data.events ? data.operations[operation].events / data.events : null];
          return <tr key={operation}><td>{operationLabels[operation]}</td><td><Meter value={synthetic} color={NORMAL} text={percent(synthetic, 1)} /></td><td><Meter value={live} color={LIVE_COLOR} text={percent(live, 1)} /></td></tr>;
        })}
      </Table>
      <div className="inv-body ml-after"><p className="net-note">Because the mix differs, everything below compares events of the same operation.</p></div>
    </Panel>
  );
}

function Differences({ data, feature, operation, onSelect }: {
  data: Data; feature: string; operation: Operation; onSelect: (feature: string, operation: Operation) => void;
}) {
  const find = (name: string, key: Operation) => data.comparisons.find((item) => item.feature === name && item.operation === key);
  return (
    <Panel id="ml-differences" title="Where live inputs differ" subtitle="0 means the same binned distribution, 1 means no overlap. Select a value to see the distributions.">
      <Table label="Distribution differences" head={['Feature', ...OPERATIONS.map((key) => <>{SCOPES[key]}<span className="table-meta">n = {formatCount(data.operations[key].events)} live</span></>)]} className="ml-heat">
        {PLOTTED.map((name) => <tr key={name}><td>{names[name]}</td>{OPERATIONS.map((key) => {
          const value = find(name, key)?.distance ?? null;
          return <td key={key}><button type="button" data-difference={`${name}:${key}`} aria-pressed={name === feature && key === operation} style={{ '--heat': value ?? 0 } as React.CSSProperties}
            aria-label={`${names[name]}, ${SCOPES[key]}: ${ratio(value, 2)}`} onClick={() => onSelect(name, key)}>{value === null ? '—' : value.toFixed(2)}</button></td>;
        })}</tr>)}
      </Table>
      <div className="inv-body ml-after"><p className="net-note">Method: largest gap between the two cumulative distributions over the shared bins (a binned Kolmogorov–Smirnov distance). For yes or no inputs, the difference in the share of “Yes”. The samples are small and events of one wallet depend on each other, so no significance is claimed. A difference is not evidence of fraud.</p></div>
    </Panel>
  );
}

function Detail({ data, item }: { data: Data; item: Comparison }) {
  const edges = data.edges[item.feature];
  const { unit } = FEATURE_FACTS[item.feature];
  const logarithmic = data.logarithmic.includes(item.feature);
  const groups = [{ name: 'Synthetic normal validation', color: NORMAL, group: item.reference }, { name: 'Live', color: LIVE_COLOR, group: item.live }];
  return (
    <>
      {!present(item.live) ? <EmptyState>No live values are recorded for this input and operation.</EmptyState> : !edges
        ? <Table label={names[item.feature]} head={['Group', 'Events', 'Yes']}>{groups.map(({ name, color, group }) => (
          <tr key={name}><td>{name}</td><td>{formatCount(group.count)}</td><td><Meter value={(group.true ?? 0) / group.count} color={color} text={`${percent((group.true ?? 0) / group.count)} (${formatCount(group.true)})`} /></td></tr>
        ))}</Table>
        : <div className="ml-columns ml-inner">
          <Histogram label={`${names[item.feature]}, live and synthetic`} x={`${names[item.feature]}, ${unit}${logarithmic ? ', logarithmic bins' : ''}`} edges={edges}
            groups={groups.map(({ name, color, group }) => ({ name, color, counts: group.histogram ?? [], total: present(group) }))} />
          <Quantiles label="Quantiles" logarithmic={logarithmic} unit={unit} rows={groups.map(({ name, color, group }) => ({ name, color, count: present(group), values: group.quantiles }))} />
        </div>}
      <div className="inv-body ml-after"><p className="net-note">Missing: {formatCount(item.live.missing)} of {formatCount(item.live.count)} live and {formatCount(item.reference.missing)} of {formatCount(item.reference.count)} synthetic values.</p></div>
    </>
  );
}

const scoreEdges = Array.from({ length: 21 }, (_, index) => index * 5);
export function Shift() {
  const [params, change] = useUrlFilters();
  const operation = choose(operationOptions, params.get('operation'), 'LOAN_REPAID');
  const feature = PLOTTED.includes(params.get('feature') ?? '') ? params.get('feature')! : 'time_since_last_tx';
  const resource = useReport(mlApi.shift, LIVE);
  const model = useReport(mlApi.model, STATIC);
  const datasets = useReport(mlApi.datasets, STATIC);
  const settled = [resource, model, datasets].every(({ data, error }) => data || error);
  useHash(settled);
  const select = (name: string, key: Operation) => change((next) => { next.set('feature', name); next.set('operation', key); });
  return (
    <DataSection resource={resource} label="distribution shift">{(data) => {
      const item = data.comparisons.find((entry) => entry.feature === feature && entry.operation === operation);
      const scores = data.operations[operation];
      return (
        <>
          <Repayments data={data} model={model.data} />
          <p className="ml-sample" role="status"><strong>{formatCount(data.events)} live events</strong>{data.first_block_time && data.last_block_time && ` · block time ${exactTime(data.first_block_time)} to ${exactTime(data.last_block_time)}`} · compared with normal synthetic validation events, the reference of the score</p>
          <div className="ml-columns"><Rates data={data} />{datasets.data && <Mix data={data} datasets={datasets.data} />}</div>
          <Differences data={data} feature={feature} operation={operation} onSelect={select} />
          <Panel id="ml-shift-detail" title={`${names[feature]}: ${SCOPES[operation].toLowerCase()}`} subtitle={item?.distance != null ? `Difference ${item.distance.toFixed(2)}` : 'No difference can be computed'}
            action={<Segments<Operation> label="Operation" options={operationOptions} value={operation} onChange={(key) => select(feature, key)} />}>
            {item && <Detail data={data} item={item} />}
          </Panel>
          <Panel id="ml-shift-scores" title={`Scores: ${SCOPES[operation].toLowerCase()}`} subtitle="Live scores against normal events of the synthetic test split. Vertical lines mark 95 and 99.">
            {scores.events ? <Histogram label="Live and synthetic scores" x="Score" edges={scoreEdges} open={false} marks={[{ at: 95, name: 'Elevated' }, { at: 99, name: 'Critical' }]}
              groups={[{ name: 'Synthetic normal test', color: NORMAL, counts: scores.reference_scores, total: scores.reference_scores.reduce((sum, value) => sum + value, 0) },
                { name: 'Live', color: LIVE_COLOR, counts: scores.scores, total: scores.events }]} /> : <EmptyState>No live event of this operation has been scored.</EmptyState>}
          </Panel>
          <Provenance report={data}><span>Live records read {exactTime(data.measured_at)}</span></Provenance>
        </>
      );
    }}</DataSection>
  );
}
