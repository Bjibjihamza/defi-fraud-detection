import { DataSection, EmptyState, Panel, SeverityBadge } from '../../components/Monitor';
import { formatCount } from '../../lib/format';
import { useLabResource } from '../lab/useLab';
import { Table } from '../ml/parts';
import { infrastructureApi } from './api';
import type { Performance, StageId, Timing } from './api';
import { formatMs, stages } from './model';
import { eventPath } from '../../lib/navigation';
import { Go, Time } from './parts';
import type { View } from './parts';

const branches = [['NORMAL', 'Prediction only'], ['ELEVATED', 'Prediction and alert'], ['CRITICAL', 'Prediction, alert and audit proof']] as const;

function Pipeline({ view: { status } }: { view: View }) {
  const database = status?.database;
  return (
    <Panel id="infra-pipeline" title="Transaction lifecycle" subtitle="Stored current records per stage since the first event, and the work that is waiting now.">
      {!status?.stages ? <EmptyState>PostgreSQL is unavailable, so the recorded stages are unknown.</EmptyState> : <>
        <ol className="infra-flow">{status.stages.map((stage, index) => {
          const { title, unit, about } = stages[stage.id as StageId];
          return <li key={stage.id} data-stage={stage.id} title={about}>
            <small>{index + 1}. {title}</small><strong>{formatCount(stage.count)}</strong><span>{unit}</span>
            <span className={stage.pending ? 'is-waiting' : 'text-dim'}>{stage.pending === null ? 'Waiting work not recorded' : `${formatCount(stage.pending)} waiting`}</span>
            <span className="text-dim">Last: <Time value={stage.last_at} /></span>
            {stage.last_event_id && <Go className="net-link" to={eventPath(stage.last_event_id)}>Latest event</Go>}
          </li>;
        })}</ol>
        <div className="inv-body">
          <h3>After the prediction</h3>
          <ul className="infra-branches">{branches.map(([severity, path]) => <li key={severity} data-branch={severity}><SeverityBadge severity={severity} /><strong>{formatCount(database?.severities[severity])}</strong><span>{path}</span></li>)}</ul>
          <p className="net-note">Execution counts only Lab receipts, so it is lower than the events collected. An event whose session never arrived is still scored, but has no correlation. Counts are cumulative and are not a rate.</p>
        </div>
      </>}
    </Panel>
  );
}

function Rows({ items }: { items: Timing[] }) {
  return <>{items.map((item) => (
    <tr key={item.id} data-timing={item.id}>
      <td><strong>{item.title}</strong><small className="infra-boundary">{item.start} → {item.end}</small><small className="infra-boundary">{item.population}.{item.note && ` ${item.note}`}</small></td>
      <td>{formatCount(item.count)}</td>{[item.median_ms, item.mean_ms, item.p95_ms, item.minimum_ms, item.maximum_ms].map((value, index) => <td key={index}>{formatMs(value)}</td>)}
    </tr>
  ))}</>;
}

function Timings({ data }: { data: Performance }) {
  const head = ['Measurement', 'Samples', 'Median', 'Mean', 'P95', 'Minimum', 'Maximum'];
  const of = (section: Timing['section']) => data.timings.filter((item) => item.section === section);
  return <>
    <Table label="Step durations" head={head} className="infra-timings"><Rows items={of('STEP')} /></Table>
    <div className="inv-body"><h3>End to end</h3></div>
    <Table label="End-to-end durations" head={head} className="infra-timings"><Rows items={of('TOTAL')} /></Table>
    <div className="inv-body"><h3>Outbox to Kafka</h3></div>
    <Table label="Relay durations" head={head} className="infra-timings"><Rows items={of('RELAY')} /></Table>
    <div className="inv-body">
      <p className="net-note">All times come from the clock of this computer, which every container shares. Block timestamps are set by the simulator and are not used. P95 needs at least {data.p95_minimum_samples} samples. The whole recorded history is included, so these are not current speeds. Steps overlap in part, and their medians do not add up to a total.</p>
      <h3>Anchoring gas</h3>
      <p className="inv-text" data-gas>{formatCount(data.gas_used.count)} confirmed anchors, median {formatCount(data.gas_used.median)} gas each, {formatCount(data.total_gas)} gas for all mined attempts. <Go className="net-link" to="/blockchain-audit">Open Blockchain Audit</Go></p>
      <p className="net-note">Measured <Time value={data.measured_at} />. CPU, memory, disk and network use are not measured.</p>
    </div>
  </>;
}

export function PerformanceView({ view, paused }: { view: View; paused: boolean }) {
  const resource = useLabResource(infrastructureApi.performance, paused ? 3_600_000 : 60_000);
  return (
    <div className="inv-stack">
      <Pipeline view={view} />
      <Panel id="infra-timings" title="Recorded durations" subtitle="Differences between two stored times of the same record.">
        <DataSection resource={resource} label="recorded durations">{(data) => <Timings data={data} />}</DataSection>
      </Panel>
    </div>
  );
}
