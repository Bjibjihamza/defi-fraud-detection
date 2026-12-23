import { useState } from 'react';
import { Link, useLocation } from 'react-router-dom';
import { AuditLink } from '../../components/AuditLink';
import { Lifecycle } from '../../components/Lifecycle';
import { Badge, CopyHash, EmptyState, Panel, SeverityBadge } from '../../components/Monitor';
import type { Tone } from '../../components/Monitor';
import { exactTime, formatAmount, formatCount, formatScore, formatUtc, operationLabels } from '../../lib/format';
import type { LabStep, Run, RunSummary } from './api';
import { runLabel } from './LabForms';

const statuses = {
  QUEUED: ['Queued', 'muted'], RUNNING: ['Running', 'chain'], SUCCEEDED: ['Succeeded', 'normal'],
  PREPARING: ['Preparing', 'muted'], SUBMITTED: ['Submitted', 'chain'], MINED: ['Mined', 'normal'],
  FAILED: ['Failed', 'critical'], INCOMPLETE: ['Incomplete', 'elevated'],
  CONFIRMED: ['Confirmed', 'normal'], PENDING: ['Pending', 'muted'],
  COMPLETE: ['Complete', 'normal'], NOT_APPLICABLE: ['Not applicable', 'muted'], NOT_RECORDED: ['Not recorded', 'muted'],
} as const satisfies Record<string, readonly [string, Tone]>;

function Status({ value }: { value: keyof typeof statuses }) {
  const [label, tone] = statuses[value];
  return <Badge tone={tone}>{label}</Badge>;
}

export function RecentRuns({ items, selected, setSelected }: {
  items: RunSummary[]; selected: string; setSelected: (id: string) => void;
}) {
  return (
    <Panel id="lab-runs" title="Recent runs" subtitle="Select a manual operation or campaign to inspect">
      {items.length ? (
        <div className="lab-run-list">
          {items.map((item) => (
            <button className="lab-run-button" type="button" key={item.run_id}
              aria-pressed={item.run_id === selected} onClick={() => setSelected(item.run_id)}>
              <span><strong>{runLabel(item.request)}</strong><small>{formatUtc(item.created_at)} UTC</small></span>
              <Status value={item.status} />
            </button>
          ))}
        </div>
      ) : <EmptyState>No transactions have been submitted from the Lab.</EmptyState>}
    </Panel>
  );
}

function Overview({ step, decimals }: { step: LabStep; decimals?: number }) {
  const location = useLocation();
  const prediction = step.prediction;
  return (
    <div className="lab-focus">
      <div>
        <h3>Transaction lifecycle</h3>
        <Lifecycle values={step.stages} />
      </div>
      <div className="lab-insight">
        <h3>Transaction detail</h3>
        {step.error && <p className="lab-error" role="status">{step.error}</p>}
        <dl>
          <div><dt>Operation</dt><dd>{operationLabels[step.operation]}</dd></div>
          <div><dt>Actor</dt><dd><CopyHash value={step.actor} label="operation actor address" /></dd></div>
          {step.recipient && <div><dt>Recipient</dt><dd><CopyHash value={step.recipient} label="operation recipient address" /></dd></div>}
          <div><dt>Amount</dt><dd>{decimals === undefined ? `${step.amount_raw} raw units` : `${formatAmount(step.amount_raw, decimals)} DUSD`}</dd></div>
          {step.loan_id && <div><dt>Loan</dt><dd>#{step.loan_id}</dd></div>}
          <div><dt>Transaction</dt><dd><CopyHash value={step.tx_hash} label="Lab transaction hash" /></dd></div>
          <div><dt>Block</dt><dd>{formatCount(step.block_number)}{step.block_timestamp && <time dateTime={step.block_timestamp}>{exactTime(step.block_timestamp)}</time>}</dd></div>
          <div><dt>Canonical event</dt><dd>{step.canonical === true ? `Revision ${step.revision}` : step.canonical === false ? 'Orphaned' : step.state === 'FAILED' ? 'Not applicable' : 'Pending'}</dd></div>
        </dl>
        {step.event_id && <Link className="button" state={{ from: `${location.pathname}${location.search}` }}
          to={`/investigation/${encodeURIComponent(step.event_id)}${step.revision === null ? '' : `?revision=${step.revision}`}`}>Investigate transaction</Link>}
        <h3>Risk assessment</h3>
        {prediction ? (
          <>
            <div className="lab-score"><strong>{formatScore(prediction.risk_score)}</strong><span>/ 100</span><SeverityBadge severity={prediction.severity} /></div>
            <p className="lab-hint">Elevated ≥ {formatScore(prediction.elevated_threshold)} · Critical ≥ {formatScore(prediction.critical_threshold)}</p>
            <p className="lab-hint font-mono">{prediction.model_version}</p>
          </>
        ) : <p className="lab-hint">{step.stages.prediction.state === 'NOT_APPLICABLE' ? 'No score applies to this operation.' : 'No prediction has been recorded.'}</p>}
        <h3>Audit status</h3>
        <dl>
          <div><dt>Alert ID</dt><dd><CopyHash value={step.alert?.alert_id ?? null} label="Lab alert identifier" /></dd></div>
          <div><dt>Proof</dt><dd><Status value={step.proof?.status ?? step.stages.proof.state} /></dd></div>
          <div><dt>Anchor</dt><dd><CopyHash value={step.proof?.anchor_tx_hash ?? null} label="Lab anchoring transaction hash" />
            {step.proof?.anchor_block != null && <small>Block {step.proof.anchor_block}</small>}</dd></div>
          {step.proof?.submitted_at && <div><dt>Anchor submitted</dt><dd><time dateTime={step.proof.submitted_at}>{exactTime(step.proof.submitted_at)}</time></dd></div>}
        </dl>
        {step.alert && step.proof && <AuditLink alertId={step.alert.alert_id} />}
      </div>
    </div>
  );
}

export function RunTracker({ run, decimals }: { run: Run; decimals?: number }) {
  const [position, setPosition] = useState(1);
  const focused = run.steps.find((step) => step.position === position) ?? run.steps[0];
  const finished = run.successful + run.failed + run.incomplete + run.skipped;
  return (
    <Panel id="lab-tracker" title="Execution tracker" subtitle={runLabel(run.request)} action={<Status value={run.status} />}>
      <div className="lab-execution">
        {run.request.kind === 'campaign' && <p className="lab-hint">
          Seed {run.request.seed} · interval {run.request.pace_percent}% · wall delay {run.request.delay_ms} ms
        </p>}
        <progress aria-label="Execution progress" value={finished} max={run.planned_transactions} />
        <p className="lab-run-counts">{run.successful} successful · {run.failed} failed · {run.incomplete} incomplete · {run.skipped} skipped · {run.planned_transactions} planned</p>
        {run.error && <p className="lab-error" role="status">{run.error}</p>}
        {run.steps.length > 0 ? (
          <>
            <div className="table-scroll lab-results" tabIndex={0} role="region" aria-label="Execution results">
              <table className="data-table">
                <thead><tr><th scope="col">Step</th><th scope="col">Transaction</th><th scope="col">Execution</th><th scope="col">Risk score</th><th scope="col">Alert</th><th scope="col">Proof</th></tr></thead>
                <tbody>{run.steps.map((step) => (
                  <tr key={step.position}>
                    <td><button type="button" className="lab-step" aria-pressed={step.position === focused.position}
                      onClick={() => setPosition(step.position)}>{step.position}. {operationLabels[step.operation]}</button></td>
                    <td><CopyHash value={step.tx_hash} label="execution transaction hash" /></td>
                    <td><Status value={step.state} /></td>
                    <td>{step.prediction ? <span className="lab-result-risk"><SeverityBadge severity={step.prediction.severity} />{formatScore(step.prediction.risk_score)}</span> : '—'}</td>
                    <td><CopyHash value={step.alert?.alert_id ?? null} label="execution alert identifier" /></td>
                    <td>{step.proof ? <Status value={step.proof.status} /> : '—'}</td>
                  </tr>
                ))}</tbody>
              </table>
            </div>
            <Overview step={focused} decimals={decimals} />
          </>
        ) : <EmptyState>{run.status === 'FAILED' ? 'No transaction was recorded for this run.' : 'Waiting for the runner to prepare the first operation.'}</EmptyState>}
      </div>
    </Panel>
  );
}
