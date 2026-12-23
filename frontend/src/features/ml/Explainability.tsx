import { useMemo } from 'react';
import { Link, useLocation } from 'react-router-dom';
import { monitoringApi } from '../../api/client';
import { DataSection, EmptyState, Panel, SeverityBadge } from '../../components/Monitor';
import { useUrlFilters } from '../../components/SortableTable';
import { exactTime, formatCount, formatScore, formatUtc, operationLabels } from '../../lib/format';
import { FEATURE_GROUPS } from '../investigation/model';
import { eventPath, here } from '../../lib/navigation';
import { investigationApi } from '../investigation/api';
import { useLabResource } from '../lab/useLab';
import { Attribution } from './Attribution';
import { LIVE, STATIC, mlApi } from './api';
import type { Explainability as Data } from './api';
import { OPERATIONS, SCOPES, percent, ratio } from './model';
import { Provenance, Table, useHash, useReport } from './parts';

const names = Object.fromEntries(FEATURE_GROUPS.flatMap(({ features }) => features).map(({ key, label }) => [key, label]));

function Bars({ items, format }: { items: { feature: string; value: number; low?: number; high?: number }[]; format: (value: number) => string }) {
  const top = Math.max(...items.map(({ value, high }) => high ?? value));
  return (
    <ol className="ml-bars">{[...items].sort((a, b) => b.value - a.value).map(({ feature, value, low, high }) => (
      <li key={feature} data-importance={feature} data-value={value} title={low !== undefined ? `Range over repeats: ${format(low)} to ${format(high!)}` : undefined}>
        <span>{names[feature]}</span><div aria-hidden="true"><i style={{ width: `${Math.max(0, 100 * value / top)}%` }} /></div><b>{format(value)}</b>
      </li>
    ))}</ol>
  );
}

function Global({ data }: { data: Data }) {
  const { importance } = data;
  return (
    <div className="ml-columns">
      <Panel id="ml-permutation" title="Permutation importance" subtitle="Loss of average precision when one input is shuffled">
        <div className="inv-body">
          <Bars items={importance.features.map((item) => ({ feature: item.feature, value: item.permutation_mean, low: item.permutation_min, high: item.permutation_max }))} format={(value) => value.toFixed(3)} />
          <p className="net-note">Mean of {importance.repeats} shuffles on {formatCount(importance.test_events)} test events. Average precision without shuffling: {ratio(importance.baseline_average_precision)}. Related inputs can share information, so shuffling one alone can understate it.</p>
        </div>
      </Panel>
      <Panel id="ml-impurity" title="Impurity importance" subtitle="Share of training-time split improvement">
        <div className="inv-body">
          <Bars items={importance.features.map((item) => ({ feature: item.feature, value: item.impurity }))} format={(value) => percent(value, 1)} />
          <p className="net-note">Computed from the training data inside the trees. It favours inputs with many distinct values and does not measure performance on new events. The operation type ranks high partly because every training repayment is normal.</p>
        </div>
      </Panel>
    </div>
  );
}

function Covered() {
  const resource = useReport(mlApi.coverage, LIVE);
  return (
    <Panel id="ml-coverage" title="Explanation coverage" subtitle="Event explanations are built offline with the report, not when an event is scored.">
      <DataSection resource={resource} label="explanation coverage">{(data) => (
        <div className="inv-body">
          <p className="ml-headline" role="status"><strong>{formatCount(data.explained)} of {formatCount(data.predictions)}</strong> current predictions have an explanation.</p>
          <dl className="inv-facts">
            <div><dt>Built</dt><dd>{exactTime(data.generated_at)}</dd></div>
            <div><dt>Latest prediction</dt><dd>{data.latest_scored_at ? exactTime(data.latest_scored_at) : 'None'}</dd></div>
            <div><dt>Without explanation</dt><dd>{formatCount(data.not_explained)}</dd></div>
          </dl>
          {data.not_explained > 0 && data.first_not_explained_at && <p className="inv-caution">{formatCount(data.not_explained)} prediction{data.not_explained === 1 ? ' has' : 's have'} no explanation. The first was scored {exactTime(data.first_not_explained_at)}. They show “Explanation unavailable” until the report is rebuilt.</p>}
        </div>
      )}</DataSection>
    </Panel>
  );
}

function Individual({ data }: { data: Data }) {
  const location = useLocation();
  const [params, change] = useUrlFilters();
  const alerts = useLabResource(monitoringApi.alerts, LIVE);
  const wanted = params.get('event');
  const listed = !wanted || !alerts.data || alerts.data.items.some(({ event_id }) => event_id === wanted);
  // A linked event need not be among the recent alerts. Showing another one instead would be wrong.
  const read = useMemo(() => wanted && !listed && /^[1-9]\d{0,18}:0x[0-9a-f]{64}:\d{1,10}$/.test(wanted)
    ? (signal: AbortSignal) => investigationApi.detail(wanted, null, signal) : null, [wanted, listed]);
  const linked = useLabResource(read, STATIC);
  return (
    <Panel id="ml-individual" title="One event" subtitle="Exact Shapley values for the raw output of the frozen forest">
      <DataSection resource={alerts} label="recent alerts">{({ items }) => {
        const event = linked.data?.transaction;
        const selected = wanted ? items.find(({ event_id }) => event_id === wanted) ?? event : items[0];
        if (!data.attribution) return <EmptyState>No event explanation was built with this report.</EmptyState>;
        if (wanted && !selected) return <EmptyState>{!read ? 'This link does not contain a valid event identifier.' : linked.error ?? 'Loading the linked event'}</EmptyState>;
        if (!selected) return <EmptyState>No alert is available to explain.</EmptyState>;
        return (
          <div className="ml-columns ml-inner">
            <ul className="ml-events" aria-label="Recent alerts">{items.map((item) => (
              <li key={item.alert_id}><button type="button" aria-pressed={item === selected} onClick={() => change((next) => { next.set('event', item.event_id); })}>
                <span>{operationLabels[item.operation]}<small>{formatUtc(item.raised_at)} UTC</small></span><b>{formatScore(item.risk_score)}</b><SeverityBadge severity={item.severity} /></button></li>
            ))}</ul>
            <div>{selected === event && <p className="inv-body ml-linked">Linked event: {operationLabels[event.operation]}, {formatUtc(event.block_timestamp)} UTC block time. It is not one of the recent alerts.</p>}
              <Attribution eventId={selected.event_id} operation={selected.operation} />
              <p className="inv-body"><Link className="net-link" to={eventPath(selected.event_id, selected.revision, 'features')} state={here(location)}>Open this event in the Investigation Center</Link></p></div>
          </div>
        );
      }}</DataSection>
    </Panel>
  );
}

export function Explainability() {
  const resource = useReport(mlApi.explainability, STATIC);
  useHash(Boolean(resource.data));
  return (
    <DataSection resource={resource} label="explainability">{(data) => (
      <>
        <Panel id="ml-kinds" title="Three different questions" subtitle="These measures are not interchangeable, and none of them shows a cause.">
          <Table label="Explanation methods" head={['Method', 'Question', 'Data used', 'Describes']} className="ml-schema">
            <tr><td><strong>Permutation importance</strong></td><td>How much worse does the ranking get without this input?</td><td>Labelled test split</td><td>The model as a whole</td></tr>
            <tr><td><strong>Impurity importance</strong></td><td>How much did splits on this input separate the training classes?</td><td>Training data</td><td>The model as a whole</td></tr>
            <tr><td><strong>Shapley attribution</strong></td><td>Why does the raw output of this event differ from that of normal events of the same operation?</td><td>The event and validation normals</td><td>One event</td></tr>
          </Table>
        </Panel>
        <Global data={data} />
        <Covered />
        <Individual data={data} />
        {data.attribution && <Panel id="ml-attribution-method" title="How event explanations are checked" subtitle="Built offline for the exact frozen model and preprocessing">
          <div className="inv-body"><ul className="ml-points">
            <li><strong>Target.</strong> The raw output: the average share of anomalous training weight in the leaves that an event reaches. It is not a probability of fraud and not the 0–100 score.</li>
            <li><strong>Baseline.</strong> All normal events of the revised validation split with the same operation: {OPERATIONS.map((key) => `${formatCount(data.attribution!.backgrounds[key].events)} ${SCOPES[key].toLowerCase()}`).join(', ')}. The operation type therefore contributes zero.</li>
            <li><strong>Additivity.</strong> For all {formatCount(data.attribution.events)} explained live predictions, the baseline and contributions add up to the model output. Largest difference: {data.attribution.largest_additivity_error.toExponential(1)}.</li>
            <li><strong>Limit.</strong> Inputs are replaced independently, so some compared combinations may not occur in practice. Events scored after the last report build have no explanation yet.</li>
          </ul></div>
        </Panel>}
        <Provenance report={data} />
      </>
    )}</DataSection>
  );
}
