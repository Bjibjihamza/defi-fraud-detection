import { X } from 'lucide-react';
import { useMemo } from 'react';
import type { ReactNode } from 'react';
import { Link, useLocation } from 'react-router-dom';
import { AuditLink } from '../../components/AuditLink';
import { CopyHash, SeverityBadge } from '../../components/Monitor';
import { exactTime, formatAmount, formatCount, formatScore, operationLabels } from '../../lib/format';
import { eventPath, here, runPath } from '../../lib/navigation';
import { AuditBadge } from '../investigation/parts';
import { labApi } from '../lab/api';
import { useLabResource } from '../lab/useLab';
import { readNetwork } from './api';
import type { NetworkEvent, Snapshot } from './api';
import { countRisks, nameOf, riskOf, walletView } from './model';
import type { Relation, Risk } from './model';
import { riskLabels } from './NetworkFilters';

const roles = { actor: 'Configured test wallet', recipient: 'Configured receive-only wallet', lending_protocol: 'Lending protocol contract' };

interface PanelProps { snapshot: Snapshot; select: (id: string) => void }

function Row({ label, children }: { label: string; children: ReactNode }) {
  return <div><dt>{label}</dt><dd>{children}</dd></div>;
}

function Header({ kind, title, close }: { kind: string; title: string; close: () => void }) {
  return (
    <div className="net-panel-header">
      <div><small>{kind}</small><h2>{title}</h2></div>
      <button type="button" className="icon-button" aria-label="Close details" onClick={close}><X size={16} /></button>
    </div>
  );
}

function RiskCounts({ risks }: { risks: Record<Risk, number> }) {
  return (
    <ul className="net-risks">
      {(Object.keys(risks) as Risk[]).map((risk) => (
        <li key={risk}><span className={`net-dot risk-${risk}`} aria-hidden="true" />{riskLabels[risk]} <strong>{risks[risk]}</strong></li>
      ))}
    </ul>
  );
}

export function EventList({ events, snapshot, select, selected, limit = 6 }: PanelProps & {
  events: NetworkEvent[]; selected?: string; limit?: number;
}) {
  return (
    <>
      <ul className="net-events">
        {events.slice(0, limit).map((event) => (
          <li key={event.event_id}>
            <button type="button" aria-pressed={event.event_id === selected} onClick={() => select(event.event_id)}>
              <span><strong>{operationLabels[event.operation]}</strong>
                <small>{nameOf(event.source, snapshot.entities)} → {nameOf(event.target, snapshot.entities)}</small></span>
              <span className="font-mono">{formatAmount(event.amount_raw, snapshot.token_decimals)}</span>
              <span className={`net-dot risk-${riskOf(event)}`} title={riskLabels[riskOf(event)]} />
            </button>
          </li>
        ))}
      </ul>
      {events.length > limit && <p className="net-note">Newest {limit} of {formatCount(events.length)}. The full list is below the graph.</p>}
    </>
  );
}

export function WalletPanel({ address, snapshot, select }: PanelProps & { address: string }) {
  const location = useLocation();
  const entity = snapshot.entities.find((item) => item.address === address);
  const configured = entity?.role === 'actor' || entity?.role === 'recipient';
  const readBalance = useMemo(() => configured || entity?.type === 'contract' ? labApi.wallets : null, [configured, entity?.type]);
  const readLoans = useMemo(() => entity?.role === 'actor' ? (signal: AbortSignal) => labApi.wallet(address, 0, signal) : null, [address, entity?.role]);
  const chain = useLabResource(readBalance, 10_000);
  const detail = useLabResource(readLoans, 10_000);
  const wallet = chain.data?.wallets.find((item) => item.address === address);
  const balance = entity?.type === 'contract' ? chain.data?.pool_balance_raw : wallet?.token_balance_raw;
  const view = walletView(address, snapshot.events);
  const lifetime = entity?.lifetime;
  const dusd = (raw: string | bigint) => `${formatAmount(String(raw), snapshot.token_decimals)} DUSD`;
  return (
    <>
      <Header kind={entity?.type === 'contract' ? 'Smart contract' : 'Wallet'} title={nameOf(address, snapshot.entities)} close={() => select('')} />
      <p className="net-address"><code>{address}</code><CopyHash value={address} label="wallet address" compact /></p>
      <p className="net-note">{entity?.role ? `${roles[entity.role]}. The name comes from the local deployment and is not a verified identity.` : 'This address has no configured label.'}</p>

      <h3>Current on-chain state</h3>
      {!readBalance ? <p className="net-note">Live balances are available for configured wallets only.</p> : (
        <dl>
          <Row label={entity?.type === 'contract' ? 'Lending pool' : 'DUSD balance'}>{balance ? dusd(balance) : chain.error ? 'Unavailable' : 'Loading'}</Row>
          {wallet && <Row label="Test ETH">{formatAmount(wallet.eth_balance_wei, 18)}</Row>}
          {chain.data && <Row label="Read at block">{formatCount(chain.data.block_number)}{chain.error && ' (stale)'}</Row>}
        </dl>
      )}
      {readLoans && (detail.data ? detail.data.loans.length ? (
        <><p className="net-note">{detail.data.loans.length} active loans</p>
          <ul className="net-loans">{detail.data.loans.map((loan) => (
            <li key={loan.loan_id}><span>Loan #{loan.loan_id}</span><strong>{dusd(loan.outstanding_raw)} due</strong></li>
          ))}</ul></>
      ) : <p className="net-note">No active loans.</p> : <p className="net-note">{detail.error ? 'Loans are unavailable.' : 'Loading loans'}</p>)}

      <h3>In the current filters</h3>
      <dl>
        <Row label="Incoming">{view.incoming} · {dusd(view.incomingRaw)}</Row>
        <Row label="Outgoing">{view.outgoing} · {dusd(view.outgoingRaw)}</Row>
      </dl>
      <RiskCounts risks={view.risks} />
      <p className="net-note">Severity describes individual operations. It does not classify this address.</p>
      {view.peers.length > 0 && <><h4>Counterparties</h4>
        <ul className="net-peers">{view.peers.map(([peer, count]) => (
          <li key={peer}><button type="button" onClick={() => select(peer)}>{nameOf(peer, snapshot.entities)} <small>{count}</small></button></li>
        ))}</ul></>}

      <h3>Lifetime, canonical events</h3>
      {lifetime ? (
        <dl>
          <Row label="Incoming">{lifetime.incoming_count} · {dusd(lifetime.incoming_raw)}</Row>
          <Row label="Outgoing">{lifetime.outgoing_count} · {dusd(lifetime.outgoing_raw)}</Row>
          <Row label="Counterparties">{lifetime.counterparties}</Row>
          <Row label="Alerts">{lifetime.critical_alerts} critical · {lifetime.elevated_alerts} elevated</Row>
          <Row label="Latest activity">{exactTime(lifetime.latest_at)}</Row>
        </dl>
      ) : <p className="net-note">No canonical events recorded.</p>}

      {view.events.length > 0 && <><h3>Recent matching operations</h3>
        <EventList events={view.events} snapshot={snapshot} select={select} /></>}
      <Link className="button" state={here(location)}
        to={`/investigation?wallet=${address}`}>Investigate this wallet’s transactions</Link>
      {configured && <Link className="button" state={here(location)} to={`/transaction-lab?wallet=${address}`}>Open in Transaction Lab</Link>}
    </>
  );
}

export function EventPanel({ event, snapshot, select, notice }: PanelProps & { event: NetworkEvent; notice?: string }) {
  const location = useLocation();
  // Runs of the legacy dashboard are listed, but the Lab does not hold them.
  const inLab = snapshot.runs.some(({ run_id, kind }) => run_id === event.run_id && kind !== 'dashboard');
  const address = (value: string) => (
    <span className="net-party"><button type="button" onClick={() => select(value)}>{nameOf(value, snapshot.entities)}</button>
      <CopyHash value={value} label="party address" /></span>
  );
  return (
    <>
      <Header kind="Transaction" title={operationLabels[event.operation]} close={() => select('')} />
      {notice && <p className="resource-error" role="status">{notice}</p>}
      <p className="net-amount">{formatAmount(event.amount_raw, snapshot.token_decimals)} <span>DUSD</span></p>
      <dl>
        <Row label="From">{address(event.source)}</Row>
        <Row label="To">{address(event.target)}</Row>
        <Row label="Raw amount"><code>{event.amount_raw}</code></Row>
        {event.loan_id && <Row label="Loan">#{event.loan_id}</Row>}
        <Row label="Transaction"><CopyHash value={event.tx_hash} label="transaction hash" /></Row>
        <Row label="Event ID"><CopyHash value={event.event_id} label="event identifier" /> <small>log {event.log_index}</small></Row>
        <Row label="Block">{formatCount(event.block_number)}</Row>
        <Row label="Block time">{exactTime(event.block_timestamp)}</Row>
        <Row label="Chain status">Canonical · revision {event.revision}</Row>
        {event.run_id && <Row label="Run"><CopyHash value={event.run_id} label="run identifier" />
          {inLab && <> <Link className="net-link" state={here(location)} to={runPath(event.run_id, { tx: event.tx_hash })}>Open in the Lab</Link></>}</Row>}
      </dl>
      <h3>Model prediction</h3>
      {event.risk_score === null ? <p className="net-note">Awaiting a prediction. This is not a normal result.</p> : (
        <>
          <p className="net-score"><strong>{formatScore(event.risk_score)}</strong> / 100 <SeverityBadge severity={event.severity} /></p>
          <p className="net-note"><code>{event.model_version}</code><br />An experimental anomaly score, not proof of fraud.
            {event.operation === 'LOAN_REPAID' && ' Live repayments differ from the training data and are flagged routinely.'}</p>
        </>
      )}
      <h3>Alert and audit proof</h3>
      <dl>
        <Row label="Alert">{event.alert_id ? <CopyHash value={event.alert_id} label="alert identifier" /> : event.severity === 'NORMAL' ? 'None for a normal score' : 'Not recorded'}</Row>
        <Row label="Proof">{event.proof_status ? <AuditBadge status={event.anchor_orphaned_at ? 'ANCHOR_ORPHANED' : event.proof_status} />
            : event.severity === 'CRITICAL' ? 'Not requested yet' : 'Critical alerts only'}</Row>
        {event.anchor_tx_hash && <Row label="Anchor"><CopyHash value={event.anchor_tx_hash} label="anchor transaction hash" />
          {event.anchor_block !== null && <small> block {event.anchor_block}</small>}</Row>}
      </dl>
      <Link className="button" state={here(location)}
        to={eventPath(event.event_id, event.revision)}>Investigate transaction</Link>
      {event.alert_id && event.proof_status && <AuditLink alertId={event.alert_id} />}
    </>
  );
}

export function RelationPanel({ relation, snapshot, select }: PanelProps & { relation: Relation }) {
  const { entities, token_decimals: decimals } = snapshot;
  return (
    <>
      <Header kind="Aggregated relationship" title={operationLabels[relation.operation]} close={() => select('')} />
      <p className="net-amount">{formatAmount(String(relation.total), decimals)} <span>DUSD</span></p>
      <dl>
        <Row label="From">{nameOf(relation.source, entities)}</Row>
        <Row label="To">{nameOf(relation.target, entities)}</Row>
        <Row label="Transactions">{relation.events.length}</Row>
        <Row label="Earliest">{exactTime(relation.earliest)}</Row>
        <Row label="Latest">{exactTime(relation.latest)}</Row>
        <Row label="Highest score">{relation.maxScore === null ? 'No scores yet' : formatScore(relation.maxScore)}</Row>
      </dl>
      <RiskCounts risks={relation.risks} />
      <p className="net-note">The edge uses the highest severity present. It is not an average and does not describe every transaction.</p>
      <h3>Underlying transactions</h3>
      <EventList events={relation.events} snapshot={snapshot} select={select} limit={50} />
    </>
  );
}

/** A selected event left the result set. Ask the backend why instead of guessing. */
export function MissingEvent({ id, snapshot, select }: PanelProps & { id: string }) {
  const read = useMemo(() => (signal: AbortSignal) => readNetwork(`tx_hash=${id.split(':')[1]}`, signal), [id]);
  const lookup = useLabResource(read, 10_000);
  const event = lookup.data?.events.find((item) => item.event_id === id);
  if (event) return <EventPanel event={event} snapshot={{ ...snapshot, entities: lookup.data!.entities }} select={select} notice="Outside the current filters or the newest results." />;
  return (
    <>
      <Header kind="Transaction" title="Not in the canonical chain" close={() => select('')} />
      <p className="net-note">{lookup.data ? 'The backend no longer lists this event as canonical. A chain reorganization may have retracted it.' : lookup.error ?? 'Checking the event status'}</p>
      <CopyHash value={id} label="event identifier" />
    </>
  );
}

export function NetworkSummary({ snapshot, select }: PanelProps) {
  return (
    <>
      <div className="net-panel-header"><div><small>Details</small><h2>Select a wallet or transaction</h2></div></div>
      <p className="net-note">Arrows follow the money. Wallet to wallet for payments, protocol to borrower for loans, and borrower to protocol for repayments.</p>
      <RiskCounts risks={countRisks(snapshot.events)} />
      <h3>Newest matching operations</h3>
      <EventList events={snapshot.events} snapshot={snapshot} select={select} />
    </>
  );
}
