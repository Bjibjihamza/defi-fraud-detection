import { Link } from 'react-router-dom';
import { CopyHash, EmptyState, LoadingState, Panel } from '../../components/Monitor';
import { proofPath } from '../../components/AuditLink';
import { exactTime, formatCount, formatDuration } from '../../lib/format';
import { useLabResource } from '../lab/useLab';
import { auditApi } from './api';
import type { AnchorState, Sample, Statistics } from './api';
import { ANCHOR_STATES } from './parts';

/** One column per confirmed proof in confirmation order, on a scale that starts at zero. */
function Columns({ title, boundary, samples, value, format, stats }: {
  title: string; boundary: string; samples: Sample[]; value: (sample: Sample) => number;
  format: (value: number) => string; stats: Statistics;
}) {
  const top = Math.max(...samples.map(value));
  const median = stats.median ?? 0;
  return (
    <figure className="aud-chart">
      <figcaption><strong>{title}</strong><span>{boundary}</span></figcaption>
      <dl>
        <div><dt>Median</dt><dd>{format(median)}</dd></div>
        <div><dt>Mean</dt><dd>{format(stats.mean ?? 0)}</dd></div>
        <div><dt>Range</dt><dd>{format(stats.minimum ?? 0)} – {format(stats.maximum ?? 0)}</dd></div>
      </dl>
      <div className="aud-columns">
        <span>{format(top)} (scale starts at 0)</span>
        <ol style={{ gridTemplateColumns: `repeat(${samples.length}, minmax(0, 1fr))` }}>
          {samples.map((sample) => (
            <li key={sample.alert_id}><Link to={proofPath(sample.alert_id)} state={{ from: '/blockchain-audit' }}
              data-tip={`${format(value(sample))} · ${exactTime(sample.confirmed_at)}`}
              aria-label={`${title}: ${format(value(sample))}, confirmed ${exactTime(sample.confirmed_at)}`}>
              <i style={{ height: `${value(sample) / top * 100}%` }} /></Link></li>
          ))}
        </ol>
        <b style={{ bottom: `${median / top * 100}%` }} aria-hidden="true" />
      </div>
      <small>{samples.length === stats.count ? `n = ${stats.count}` : `Newest ${samples.length} of n = ${stats.count}`}, oldest to newest. Dashed line: median.</small>
    </figure>
  );
}

export function Overview() {
  const { data, error } = useLabResource(auditApi.summary, 10_000);
  if (!data) return <section className="panel inv-waiting">{error ? <p className="resource-error" role="alert">{error}</p> : <LoadingState label="Loading audit summary" lines={5} />}</section>;
  const count = (...states: AnchorState[]) => states.reduce((sum, state) => sum + (data.states[state] ?? 0), 0);
  const mean = (stats: Statistics) => stats.mean === null ? '—' : formatDuration(stats.mean);
  const metrics: [string, string][] = [
    ['Audit proofs', formatCount(data.total)],
    ['Recorded as confirmed', formatCount(count('CONFIRMED'))],
    ['Pending anchors', formatCount(count('PENDING', 'SUBMITTED'))],
    ['Failed or conflicting', formatCount(count('FAILED', 'CONFLICT', 'ANCHOR_ORPHANED'))],
    ['Canonical / historical', `${formatCount(data.canonical)} / ${formatCount(data.historical)}`],
    ['Total anchor gas', formatCount(data.total_gas)],
    ['Mean anchor submission to receipt', mean(data.submission_to_receipt_ms)],
    ['Mean alert to confirmed proof', mean(data.alert_to_confirmation_ms)],
  ];
  return (
    <>
      {error && <p className="resource-error" role="alert">{error} The page shows the last data received.</p>}
      <dl className="panel net-stats inv-summary" aria-label="Audit totals">
        {metrics.map(([label, value]) => <div key={label} data-stat={label}><dt>{label}</dt><dd>{value}</dd></div>)}
      </dl>
      <p className="aud-lead">These are results stored by the audit worker. “Confirmed” means its anchor transaction was mined. It does not mean that anyone has checked the evidence since.{' '}
        <Link className="net-link" to="/blockchain-audit/lab">Verify a proof yourself</Link></p>
      <Panel id="aud-performance" title="Audit performance" subtitle="Confirmed anchors on local Anvil. Not comparable with the cost or speed of public Ethereum.">
        {!data.samples.length ? <EmptyState>No confirmed anchors have been recorded yet.</EmptyState> : (
          <div className="aud-charts">
            <Columns title="Gas per anchor" boundary="From the anchor receipt" samples={data.samples} stats={data.gas_used}
              value={(sample) => sample.gas_used} format={(value) => formatCount(Math.round(value))} />
            <Columns title="Alert to confirmed proof" boundary="From the stored alert to the stored confirmation" samples={data.samples}
              stats={data.alert_to_confirmation_ms} value={(sample) => sample.alert_to_confirmation_ms} format={formatDuration} />
            <Columns title="Anchor submission to receipt" boundary="From just before sending to the stored receipt" samples={data.samples}
              stats={data.submission_to_receipt_ms} value={(sample) => sample.submission_to_receipt_ms} format={formatDuration} />
          </div>
        )}
      </Panel>
      <div className="inv-grid">
        <Panel id="aud-states" title="Proof status" subtitle={`${data.total} proofs, ${data.mined_anchor_attempts} mined anchor attempts`}>
          <ul className="aud-states">{(Object.keys(ANCHOR_STATES) as AnchorState[]).map((state) => (
            <li key={state} data-state={state}><Link to={`/blockchain-audit/proofs?state=${state}`}>{ANCHOR_STATES[state][0]}</Link>
              <span aria-hidden="true"><i style={{ width: `${data.total ? count(state) / data.total * 100 : 0}%` }} /></span><strong>{count(state)}</strong></li>
          ))}</ul>
        </Panel>
        <Panel id="aud-meaning" title="What a proof establishes">
          <ul className="aud-meaning">
            <li>A critical alert’s evidence file is stored <strong>off-chain</strong>. Only its SHA-256 digest, the alert ID, an event digest and the issuer are stored on chain.</li>
            <li>Matching digests show that the evidence is unchanged since anchoring. They do not show that the model’s prediction was right.</li>
            <li>A critical anomaly score is experimental and is not proof of fraud.</li>
            <li>Local Anvil is a development chain run by one operator. It lacks the independent guarantees of a public network.</li>
            <li>AuditRegistry: {data.registry_address ? <CopyHash value={data.registry_address} label="AuditRegistry address" /> : 'address unavailable'} on chain {data.chain_id}</li>
          </ul>
        </Panel>
      </div>
    </>
  );
}
