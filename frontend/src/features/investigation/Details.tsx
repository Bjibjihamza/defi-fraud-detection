import { useMemo } from 'react';
import { Link, useLocation, useParams, useSearchParams } from 'react-router-dom';
import type { Resource } from '../../api/client';
import { Badge, CopyHash, EmptyState, LoadingState, Panel, SeverityBadge } from '../../components/Monitor';
import { AuditLink } from '../../components/AuditLink';
import { BackLink } from '../../components/BackLink';
import { Lifecycle } from '../../components/Lifecycle';
import type { StageId } from '../../components/Lifecycle';
import { exactTime, formatAmount, formatCount, formatDuration, formatScore, formatUtc, operationLabels } from '../../lib/format';
import { eventGraphPath, eventPath, explanationPath, here, integrityPath, runPath, walletGraphPath } from '../../lib/navigation';
import { useLabResource } from '../lab/useLab';
import { Attribution } from '../ml/Attribution';
import { HOME as ML } from '../ml/model';
import '../ml/ml.css';
import { investigationApi } from './api';
import type { Execution, InvestigationDetail, PriorEvent } from './api';
import { FEATURE_COUNT, FEATURE_GROUPS, OPERATION_NOUNS, count, formatSeconds, readFeature } from './model';
import { AuditBadge, Party, Row, ScoreScale, nameOf } from './parts';

const sections = {
  overview: 'Overview', features: 'Model inputs', history: 'Wallet history', audit: 'Alert and proof', technical: 'Technical details',
} as const;
type Section = keyof typeof sections;
interface Props { detail: InvestigationDetail; execution: Resource<Execution> }

function ExecutionBadge({ execution, canonical }: { execution: Resource<Execution>; canonical: boolean }) {
  if (!execution.data) return <Badge tone="muted">{execution.error ? 'Receipt unavailable' : 'Reading receipt'}</Badge>;
  const { receipt } = execution.data;
  if (!receipt || !receipt.matches_record) return <Badge tone="elevated">{canonical ? 'Receipt does not match' : 'No longer on chain'}</Badge>;
  return <Badge tone={receipt.status === 'SUCCESS' ? 'chain' : 'critical'}>{receipt.status === 'SUCCESS' ? 'Executed successfully' : 'Reverted'}</Badge>;
}

function Assessment({ detail }: { detail: InvestigationDetail }) {
  const location = useLocation();
  const { prediction, calibration, transaction } = detail;
  const operation = OPERATION_NOUNS[transaction.operation];
  return (
    <Panel id="inv-model" title="Model assessment" subtitle="Experimental anomaly score, not a probability of fraud"
      action={<SeverityBadge severity={prediction?.severity ?? null} />}>
      <div className="inv-body">
        {!prediction ? <p className="net-note">No prediction is recorded for this revision yet. This is not a normal result.</p> : (
          <>
            <p className="net-score"><strong>{formatScore(prediction.risk_score)}</strong> / 100</p>
            <ScoreScale score={prediction.risk_score} elevated={prediction.elevated_threshold} critical={prediction.critical_threshold} />
            {calibration && <p className="inv-text">
              {calibration.lower_scoring_events === null ? 'The score' : `The model’s raw output was higher than for ${formatCount(calibration.lower_scoring_events)} of ${formatCount(calibration.validation_events)} normal ${operation}s in the validation data. The score`} ranks
              this event only against synthetic normal events of the same type.</p>}
            <dl>
              <Row label="Thresholds">Elevated ≥ {prediction.elevated_threshold} · Critical ≥ {prediction.critical_threshold}</Row>
              <Row label="Model"><code>{prediction.model_version}</code></Row>
              <Row label="Scored">{exactTime(prediction.scored_at)}</Row>
              <Row label="Inference time">{formatDuration(prediction.scoring_ms)}</Row>
              {prediction.retracted_at && <Row label="Retracted">{exactTime(prediction.retracted_at)}</Row>}
            </dl>
          </>
        )}
        {transaction.operation === 'LOAN_REPAID' && <p className="inv-caution">All 33 live repayments recorded by 22 December 2026 were flagged. Live repayment timing differs from the training data, which contains no anomalous repayments. Treat repayment alerts with particular caution. <Link to={`${ML}/shift#ml-repayments`} state={here(location)}>See the live differences</Link></p>}
        <p className="net-note ml-doc-links">{prediction && transaction.canonical && !prediction.retracted_at && <><Link to={eventPath(transaction.event_id, transaction.revision, 'features')} state={location.state}>Inputs and contributions</Link> · </>}<Link to={ML} state={here(location)}>Model documentation</Link> · <Link to={`${ML}#ml-calibration`} state={here(location)}>How the score is calibrated</Link></p>
      </div>
    </Panel>
  );
}

function Signals({ detail }: { detail: InvestigationDetail }) {
  const { features, history, transaction } = detail;
  if (!features) return null;
  const number = (key: string) => typeof features[key] === 'number' ? features[key] as number : null;
  const [average, ratio, since] = [number('avg_amount'), number('amount_ratio'), number('time_since_last_tx')];
  const operation = OPERATION_NOUNS[transaction.operation];
  const facts: [string, string][] = [
    ['Amount', average === null || ratio === null ? `No earlier ${operation} to compare with`
      : `${ratio.toFixed(2)} × the wallet’s earlier ${operation} average of ${average.toFixed(2)} DUSD`],
    ['Timing', since === null ? 'First recorded operation of this wallet' : `${formatSeconds(since)} after the wallet’s previous operation`],
    ['Activity', `${count('operation')(Number(features.tx_count_1min))} in the last minute, ${features.tx_count_1h} in the last hour`],
  ];
  if (transaction.operation === 'PAYMENT') {
    facts.push(['Recipient', features.new_recipient ? 'First payment to this recipient' : `Paid before${history?.prior_payments_to_recipient ? `, ${count('time')(history.prior_payments_to_recipient)}` : ''}`]);
  }
  facts.push(['Loans', `${features.active_loans} active before this event`]);
  return (
    <Panel id="inv-signals" title="Behavior before this event" subtitle="Recorded context. It does not show why the model gave its score.">
      <dl className="inv-body">{facts.map(([label, value]) => <Row key={label} label={label}>{value}</Row>)}</dl>
    </Panel>
  );
}

function Timeline({ detail }: { detail: InvestigationDetail }) {
  const { stages, context, transaction, proof } = detail;
  const notes: Partial<Record<StageId, string>> = {};
  if (stages.submitted.state === 'NOT_RECORDED') notes.submitted = 'Only Lab operations record their submission time.';
  if (stages.mined.state === 'COMPLETE' && !stages.mined.at) notes.mined = `In block ${transaction.block_number}. The time the receipt was seen was not recorded.`;
  if (context.missing) {
    notes.correlated = context.received_at
      ? `No session was available when the features were computed. One arrived later, at ${exactTime(context.received_at)}.`
      : 'No session was available when the features were computed.';
  }
  if (stages.alert.state === 'NOT_APPLICABLE') notes.alert = 'A normal score creates no alert.';
  if (stages.proof.state === 'NOT_APPLICABLE') notes.proof = 'Only critical alerts are anchored.';
  else if (proof?.submitted_at) notes.proof = `Anchor submitted ${exactTime(proof.submitted_at)}`;
  return (
    <Panel id="inv-lifecycle" title="Transaction lifecycle" subtitle="Recorded wall-clock times. Each duration starts at the previous recorded stage.">
      <div className="inv-body"><Lifecycle values={stages} notes={notes} durations />
        <p className="net-note">Block time is not shown here because the simulator controls it.</p></div>
    </Panel>
  );
}

function Contributions({ detail }: { detail: InvestigationDetail }) {
  const { prediction, transaction } = detail;
  const location = useLocation();
  if (!prediction || !transaction.canonical || prediction.retracted_at) return null;
  return (
    <Panel id="inv-contributions" title="Contributions to the raw model output" subtitle="Compared with normal validation events of the same operation"
      action={<Link className="net-link" to={`${explanationPath(transaction.event_id)}#ml-attribution-method`} state={here(location)}>Method</Link>}>
      <Attribution eventId={transaction.event_id} operation={transaction.operation} />
      <p className="inv-body"><Link className="net-link" to={`${explanationPath(transaction.event_id)}#ml-individual`} state={here(location)}>Compare with the model-wide importance</Link></p>
    </Panel>
  );
}

function Features({ detail }: { detail: InvestigationDetail }) {
  const location = useLocation();
  const { features, prediction, context, history } = detail;
  const all = FEATURE_GROUPS.flatMap((group) => group.features);
  const available = all.filter((feature) => readFeature(features, feature).status === 'available').length;
  const reference: Record<string, string | undefined> = history ? {
    avg_amount: `From ${count('earlier operation')(history.operations.find(({ operation }) => operation === detail.transaction.operation)?.count ?? 0)}`,
    new_recipient: history.prior_payments_to_recipient === null ? undefined : `${count('earlier payment')(history.prior_payments_to_recipient)} to this recipient`,
    active_loans: `${history.active_loans} reconstructed from earlier events`,
  } : {};
  return (
    <Panel id="inv-features" title="Model inputs" action={<Badge tone={available === FEATURE_COUNT ? 'normal' : 'elevated'}>{available} of {FEATURE_COUNT} available</Badge>}
      subtitle={prediction ? 'The exact values stored with the prediction' : 'Values stored by the enricher, not scored yet'}>
      <div className="inv-features">
        {FEATURE_GROUPS.map((group) => (
          <section key={group.title}>
            <h3>{group.title}</h3>
            <ul>{group.features.map((feature) => {
              const { status, text } = readFeature(features, feature);
              return (
                <li key={feature.key} data-feature={feature.key} data-value={features ? JSON.stringify(features[feature.key]) : undefined}>
                  <div><strong>{feature.label}</strong><code>{feature.key}</code></div>
                  <div className={status === 'available' ? 'inv-value' : 'inv-value is-missing'}>{text}</div>
                  <p>{feature.meaning}{reference[feature.key] && status === 'available' && <span> {reference[feature.key]}.</span>}</p>
                </li>
              );
            })}</ul>
          </section>
        ))}
      </div>
      <div className="inv-body">
        {available < FEATURE_COUNT && features && <p className="net-note">For unavailable numeric inputs, the frozen preprocessing uses the training median. Only the two averages also have a missing-value indicator.</p>}
        {context.missing && <p className="net-note">The off-chain session was missing. None of the 11 inputs comes from session data.</p>}
        <p className="net-note">These are inputs, not explanations. <Link to={`${ML}/data-quality#ml-features`} state={here(location)}>Feature definitions and training distributions</Link> · <Link to={`${ML}/shift?operation=${detail.transaction.operation}#ml-differences`} state={here(location)}>Live differences for this operation</Link></p>
      </div>
    </Panel>
  );
}

function AmountHistory({ detail, events }: { detail: InvestigationDetail; events: PriorEvent[] }) {
  const scale = 10 ** detail.token_decimals;
  const bars = [...[...events].reverse().map((event) => ({ id: event.event_id, value: Number(event.amount_raw) / scale, current: false })),
    { id: 'current', value: Number(detail.transaction.amount_raw) / scale, current: true }];
  const average = typeof detail.features?.avg_amount === 'number' ? detail.features.avg_amount : null;
  const top = Math.max(...bars.map(({ value }) => value), average ?? 0);
  const step = 600 / bars.length;
  const y = (value: number) => 118 - 104 * value / top;
  return (
    <figure className="inv-chart">
      <svg viewBox="0 0 600 122" preserveAspectRatio="none" role="img"
        aria-label={`Amounts of ${events.length} earlier operations of the same type, oldest first, then this event`}>
        {bars.map(({ id, value, current }, index) => (
          <rect key={id} className={current ? 'is-current' : ''} x={index * step + step * 0.12} width={step * 0.76} y={y(value)} height={118 - y(value)}>
            <title>{`${current ? 'This event' : 'Earlier'}: ${value} DUSD`}</title>
          </rect>
        ))}
        {average !== null && <line x1="0" x2="600" y1={y(average)} y2={y(average)} vectorEffect="non-scaling-stroke" />}
      </svg>
      <figcaption>
        <span><i /> Earlier, oldest first ({events.length})</span><span><i className="is-current" /> This event</span>
        {average !== null && <span><i className="is-average" /> Average of all earlier: {average.toFixed(2)} DUSD</span>}
        <span>Highest bar: {Math.max(...bars.map(({ value }) => value)).toLocaleString('en-US')} DUSD</span>
      </figcaption>
    </figure>
  );
}

function WalletHistory({ detail }: { detail: InvestigationDetail }) {
  const location = useLocation();
  const { history, labels, token_decimals: decimals, transaction } = detail;
  if (!history) return <Panel id="inv-history" title="Wallet history"><EmptyState>Not available for a historical revision. The chain that preceded it was replaced.</EmptyState></Panel>;
  const dusd = (raw: string) => `${formatAmount(raw, decimals)} DUSD`;
  return (
    <div className="inv-grid">
      <Panel id="inv-history" className="inv-wide" title={`${nameOf(history.wallet, labels)} before this event`}
        subtitle={`Only events before block ${transaction.block_number}, log ${transaction.log_index}. Later activity and current balances are excluded.`}
        action={<Link className="button" to={walletGraphPath(history.wallet)} state={here(location)}>Current wallet state in the graph</Link>}>
        <div className="inv-body">
          {!history.total && <p className="net-note">No earlier activity was recorded for this wallet.</p>}
          {history.same_operation.length > 0 && <><h3>{operationLabels[transaction.operation]} amounts</h3><AmountHistory detail={detail} events={history.same_operation} /></>}
          <dl className="inv-facts">
            <Row label="Incoming">{history.incoming.count} · {dusd(history.incoming.total_raw)}</Row>
            <Row label="Outgoing">{history.outgoing.count} · {dusd(history.outgoing.total_raw)}</Row>
            <Row label="Counterparties">{history.counterparty_count}</Row>
            <Row label="Loans">{history.active_loans} active of {history.loans_issued} issued</Row>
          </dl>
        </div>
      </Panel>
      {history.operations.length > 0 && <Panel id="inv-operations" title="Operations by the wallet">
        <div className="table-scroll"><table className="data-table"><thead><tr>{['Operation', 'Count', 'Total', 'Range', 'Latest (UTC)'].map((name) => <th key={name} scope="col">{name}</th>)}</tr></thead>
          <tbody>{history.operations.map((item) => (
            <tr key={item.operation}><td>{operationLabels[item.operation]}</td><td>{item.count}</td><td>{formatAmount(item.total_raw, decimals)}</td>
              <td>{formatAmount(item.min_raw, decimals)}–{formatAmount(item.max_raw, decimals)}</td><td>{formatUtc(item.latest_at)}</td></tr>
          ))}</tbody></table></div>
      </Panel>}
      {history.counterparties.length > 0 && <Panel id="inv-parties" title="Known counterparties" subtitle={history.counterparty_count > 10 ? 'Ten most frequent' : undefined}>
        <div className="table-scroll"><table className="data-table"><thead><tr>{['Address', 'Sent to', 'Received from', 'Latest (UTC)'].map((name) => <th key={name} scope="col">{name}</th>)}</tr></thead>
          <tbody>{history.counterparties.map((item) => (
            <tr key={item.address}><td><Party address={item.address} labels={labels} /></td><td>{item.sent}</td><td>{item.received}</td><td>{formatUtc(item.latest_at)}</td></tr>
          ))}</tbody></table></div>
      </Panel>}
      {history.recent.length > 0 && <Panel id="inv-recent" title="Previous events" subtitle={`Newest ${history.recent.length} of ${history.total}`}>
        <div className="table-scroll inv-tall" tabIndex={0} role="region" aria-label="Previous events"><table className="data-table"><thead><tr>{['Block time (UTC)', 'Operation', 'From → to', 'DUSD', ''].map((name) => <th key={name} scope="col">{name}</th>)}</tr></thead>
          <tbody>{history.recent.map((item) => (
            <tr key={item.event_id}><td>{formatUtc(item.block_timestamp)}</td><td>{operationLabels[item.operation]}</td>
              <td>{nameOf(item.source, labels)} → {nameOf(item.target, labels)}</td><td>{formatAmount(item.amount_raw, decimals)}</td>
              <td><Link className="record-link" state={location.state ?? here(location)} to={eventPath(item.event_id)}
                aria-label={`Open ${operationLabels[item.operation].toLowerCase()} of ${formatUtc(item.block_timestamp)} UTC`}>Open</Link></td></tr>
          ))}</tbody></table></div>
      </Panel>}
      {history.loans.length > 0 && <Panel id="inv-loans" title="Loans at that moment" subtitle={history.loans_issued > history.loans.length ? `${history.loans.length} of ${history.loans_issued}, active first` : 'Rebuilt from earlier loan events'}>
        <div className="table-scroll inv-tall" tabIndex={0} role="region" aria-label="Earlier loans"><table className="data-table"><thead><tr>{['Loan', 'Principal', 'Outstanding', 'Repayments', 'Issued (UTC)'].map((name) => <th key={name} scope="col">{name}</th>)}</tr></thead>
          <tbody>{history.loans.map((loan) => (
            <tr key={loan.loan_id}><td>#{loan.loan_id}</td><td>{formatAmount(loan.principal_raw, decimals)}</td><td>{formatAmount(loan.outstanding_raw, decimals)}</td><td>{loan.repayments}</td><td>{formatUtc(loan.issued_at)}</td></tr>
          ))}</tbody></table></div>
      </Panel>}
    </div>
  );
}

function Audit({ detail, execution }: Props) {
  const location = useLocation();
  const { alert_id: alert, alert_raised_at: raised, prediction, proof } = detail;
  const registry = execution.data?.registry;
  const status = !proof ? 'NONE' : proof.anchor_orphaned_at ? 'ANCHOR_ORPHANED' : proof.status;
  return (
    <div className="inv-grid">
      <Panel id="inv-alert" title="Alert" action={alert ? <SeverityBadge severity={prediction?.severity ?? null} /> : undefined}>
        {!alert ? <EmptyState>{prediction ? 'A normal score creates no alert.' : 'This event has no prediction yet, so no alert exists.'}</EmptyState> : (
          <div className="inv-body"><dl>
            <Row label="Alert ID"><CopyHash value={alert} label="alert identifier" /></Row>
            <Row label="Detected">{raised && exactTime(raised)}</Row>
            <Row label="Risk score">{prediction && formatScore(prediction.risk_score)}</Row>
            <Row label="Model"><code>{prediction?.model_version}</code></Row>
            {prediction?.retracted_at && <Row label="Retracted">{exactTime(prediction.retracted_at)}</Row>}
          </dl><p className="net-note">An experimental anomaly alert, not confirmed fraud. No analyst decision is recorded in this system.</p></div>
        )}
      </Panel>
      <Panel id="inv-proof" title="Blockchain proof" action={<AuditBadge status={status} />}>
        {!proof ? <EmptyState>{prediction?.severity === 'CRITICAL' ? 'No proof has been requested yet.' : 'Only critical alerts are anchored.'}</EmptyState> : (
          <div className="inv-body"><dl>
            <Row label="Evidence digest"><CopyHash value={proof.digest} label="evidence digest" /></Row>
            <Row label="Registry entry">{execution.error && !execution.data ? 'Unavailable' : !execution.data ? 'Reading' : !registry ? 'Not found' : registry.matches_record ? 'Same digest on chain' : 'Different digest on chain'}</Row>
            <Row label="Anchor"><CopyHash value={proof.anchor_tx_hash} label="anchor transaction hash" /></Row>
            <Row label="Anchor block">{formatCount(proof.anchor_block)}</Row>
            <Row label="Requested">{exactTime(proof.requested_at)}</Row>
            {proof.submitted_at && <Row label="Submitted">{exactTime(proof.submitted_at)}</Row>}
            {proof.confirmed_at && <Row label="Confirmed">{exactTime(proof.confirmed_at)}</Row>}
            <Row label="Gas used">{formatCount(proof.gas_used)}</Row>
            {proof.gas_cost_wei && <Row label="Gas cost">{formatAmount(proof.gas_cost_wei, 18)} test ETH</Row>}
          </dl>
            <p className="net-note">The proof shows that the evidence was not changed after anchoring. It does not show that the prediction is correct.</p>
            <div className="inv-actions">
              <AuditLink alertId={proof.alert_id}>Verify evidence in Blockchain Audit</AuditLink>
              {proof.status === 'CONFIRMED' && <Link className="button" to={integrityPath(proof.alert_id)} state={here(location)}>Open in Integrity Lab</Link>}
            </div></div>
        )}
      </Panel>
    </div>
  );
}

function Technical({ detail, execution }: Props) {
  const location = useLocation();
  const { transaction, context, revisions, run } = detail;
  const receipt = execution.data?.receipt;
  return (
    <div className="inv-grid">
      <Panel id="inv-identity" title="Event identity">
        <dl className="inv-body">
          <Row label="Transaction"><code>{transaction.tx_hash}</code> <CopyHash value={transaction.tx_hash} label="transaction hash" compact /></Row>
          <Row label="Event ID"><code>{transaction.event_id}</code> <CopyHash value={transaction.event_id} label="event identifier" compact /></Row>
          <Row label="Log index">{transaction.log_index}</Row>
          <Row label="Chain ID">{transaction.chain_id}</Row>
          <Row label="Block">{formatCount(transaction.block_number)}, position {transaction.tx_index}</Row>
          <Row label="Block hash"><code>{transaction.block_hash}</code></Row>
          <Row label="Block time">{exactTime(transaction.block_timestamp)}</Row>
          <Row label="Raw amount"><code>{transaction.amount_raw}</code></Row>
          {transaction.loan_id && <Row label="Loan">#{transaction.loan_id}{transaction.remaining_debt_raw && `, ${formatAmount(transaction.remaining_debt_raw, detail.token_decimals)} DUSD left`}</Row>}
          <Row label="Run">{run ? <>{run.kind} <CopyHash value={run.run_id} label="run identifier" />{run.kind !== 'dashboard' && <> <Link className="record-link" to={runPath(run.run_id, { tx: transaction.tx_hash })} state={here(location)}>Open in the Lab</Link></>}</> : 'Not recorded. Command-line campaigns keep no run record.'}</Row>
          <Row label="Session">{context.session_id ? <><CopyHash value={context.session_id} label="session identifier" /> {context.device_id}{context.missing && ', arrived too late to be used'}</> : 'Not recorded'}</Row>
          <Row label="Revisions">{revisions.map((item) => (
            <span key={item.revision} className="inv-revision">{item.viewable && item.revision !== transaction.revision
              ? <Link to={eventPath(transaction.event_id, item.revision, 'technical')} state={location.state}>Revision {item.revision}</Link> : `Revision ${item.revision}`}
              {item.canonical ? ' canonical' : ` historical${item.orphaned_at ? `, replaced ${exactTime(item.orphaned_at)}` : ''}`}</span>
          ))}</Row>
        </dl>
      </Panel>
      <Panel id="inv-execution" title="Blockchain execution" subtitle="Read from the local chain now"
        action={<ExecutionBadge execution={execution} canonical={transaction.canonical} />}>
        {!execution.data ? execution.error ? <p className="resource-error" role="status">{execution.error}</p> : <LoadingState label="Loading receipt" />
          : !receipt ? <EmptyState>The chain has no receipt for this transaction. A reorganization may have removed it.</EmptyState> : (
            <div className="inv-body">
              {!receipt.matches_record && <p className="inv-caution">The current receipt is in another block than this revision.</p>}
              <dl>
                <Row label="Receipt status">{receipt.status === 'SUCCESS' ? 'Success (1)' : 'Reverted (0)'}</Row>
                <Row label="Confirmations">{formatCount(receipt.confirmations)} blocks after block {formatCount(receipt.block_number)}</Row>
                <Row label="Gas used">{formatCount(receipt.gas_used)}</Row>
                <Row label="Gas price">{formatAmount(receipt.effective_gas_price, 9)} gwei</Row>
                <Row label="Gas cost">{formatAmount(receipt.gas_cost_wei, 18)} test ETH</Row>
                <Row label="Sender"><Party address={receipt.sender} labels={detail.labels} /></Row>
                <Row label="Contract">{receipt.contract_address ? <>{receipt.contract_name ?? 'Unknown'} <CopyHash value={receipt.contract_address} label="contract address" /></> : '—'}</Row>
              </dl>
              <h3>Decoded events</h3>
              {receipt.events.map((event) => (
                <div key={event.log_index} className={`inv-log ${event.selected ? 'is-selected' : ''}`}>
                  <strong>{event.contract}.{event.name}</strong> <small>log {event.log_index}{event.selected ? ', this event' : ''}</small>
                  <dl>{event.arguments.map(({ name, value }) => <Row key={name} label={name}><code>{value}</code></Row>)}</dl>
                </div>
              ))}
              <p className="net-note">Successful execution says nothing about risk. A successful transaction can receive a critical score.</p>
            </div>
          )}
      </Panel>
    </div>
  );
}

export function Details() {
  const { eventId = '' } = useParams();
  const location = useLocation();
  const [params, setParams] = useSearchParams();
  const revision = params.get('revision');
  const wanted = params.get('section') ?? 'overview';
  const section: Section = Object.hasOwn(sections, wanted) ? wanted as Section : 'overview';
  const valid = /^[1-9]\d{0,18}:0x[0-9a-f]{64}:\d{1,10}$/.test(eventId) && (revision === null || /^\d{1,18}$/.test(revision));
  const readDetail = useMemo(() => valid ? (signal: AbortSignal) => investigationApi.detail(eventId, revision, signal) : null, [eventId, revision, valid]);
  const readExecution = useMemo(() => valid ? (signal: AbortSignal) => investigationApi.execution(eventId, revision, signal) : null, [eventId, revision, valid]);
  const { data: detail, error } = useLabResource(readDetail, 10_000);
  const execution = useLabResource(readExecution, 15_000);
  const back = <BackLink fallback="/investigation" />;

  if (!detail) return (
    <div className="net inv">{back}
      <h1 className="inv-title">Transaction investigation</h1>
      <div className="panel inv-waiting">{!valid ? <EmptyState>This link does not contain a valid event identifier.</EmptyState>
        : error ? <p className="resource-error" role="alert">{error}</p> : <LoadingState label="Loading investigation" lines={5} />}</div>
    </div>
  );
  const { transaction, labels, token_decimals: decimals } = detail;
  return (
    <div className="net inv">
      {back}
      <header className="panel inv-header">
        <div>
          <small>{operationLabels[transaction.operation]} · block {formatCount(transaction.block_number)} · {exactTime(transaction.block_timestamp)}</small>
          <h1 className="inv-title">{formatAmount(transaction.amount_raw, decimals)} <span>DUSD</span></h1>
          <p className="inv-route"><Party address={detail.source} labels={labels} /> → <Party address={detail.target} labels={labels} /></p>
          <CopyHash value={transaction.tx_hash} label="transaction hash" />
        </div>
        <div className="inv-status">
          <div><SeverityBadge severity={detail.prediction?.severity ?? null} />
            <ExecutionBadge execution={execution} canonical={transaction.canonical} />
            <Badge tone={transaction.canonical ? 'normal' : 'elevated'}>{transaction.canonical ? 'Canonical' : 'Historical'} · revision {transaction.revision}</Badge></div>
          <div>{transaction.canonical && <Link className="button" to={eventGraphPath(transaction.event_id)} state={here(location)}>Show in graph</Link>}
            <Link className="button" to={walletGraphPath(transaction.actor)} state={here(location)}>Wallet in graph</Link></div>
        </div>
      </header>
      {error && <p className="resource-error" role="alert">{error} The page shows the last data received.</p>}
      <div className="net-modes inv-tabs" role="group" aria-label="Investigation sections">
        {(Object.keys(sections) as Section[]).map((key) => (
          <button key={key} type="button" aria-pressed={key === section} onClick={() => setParams((previous) => {
            const next = new URLSearchParams(previous);
            if (key === 'overview') next.delete('section'); else next.set('section', key);
            return next;
          }, { state: location.state })}>{sections[key]}</button>
        ))}
      </div>
      {section === 'overview' && <div className="inv-grid"><div className="inv-stack"><Assessment detail={detail} /><Signals detail={detail} /></div><Timeline detail={detail} /></div>}
      {section === 'features' && <><Features detail={detail} /><Contributions detail={detail} /></>}
      {section === 'history' && <WalletHistory detail={detail} />}
      {section === 'audit' && <Audit detail={detail} execution={execution} />}
      {section === 'technical' && <Technical detail={detail} execution={execution} />}
    </div>
  );
}
