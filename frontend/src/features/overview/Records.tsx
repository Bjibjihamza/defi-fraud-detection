import { AlertTriangle, ArrowDownLeft, ArrowLeftRight, ArrowUpRight, ShieldCheck } from 'lucide-react';
import { Link } from 'react-router-dom';
import { eventPath } from '../../lib/navigation';
import { AuditLink } from '../../components/AuditLink';
import type { ReactNode } from 'react';
import type { Alert, Page, Proof, Transaction } from '../../api/types';
import { Badge, CopyHash, DataSection, EmptyState, Panel, SeverityBadge } from '../../components/Monitor';
import { formatAmount, formatCount, formatScore, formatUtc, operationLabels } from '../../lib/format';
import type { Resource } from '../../api/client';

const operationIcons = { PAYMENT: ArrowLeftRight, LOAN_ISSUED: ArrowUpRight, LOAN_REPAID: ArrowDownLeft };

function Investigate({ event, revision, section }: { event: string; revision: number; section?: string }) {
  return <Link className="record-link" state={{ from: '/' }}
    to={eventPath(event, revision, section)}>Investigate</Link>;
}

export function Open({ to, children }: { to: string; children: ReactNode }) {
  return <Link className="panel-link" to={to} state={{ from: '/' }}>{children}</Link>;
}

export function RecentTransactions({ resource, decimals }: {
  resource: Resource<Page<Transaction>>; decimals?: number;
}) {
  return (
    <Panel id="transactions-title" title="Recent transactions" subtitle="Latest canonical DeFi events" action={<Open to="/investigation">All transactions</Open>}>
      <DataSection resource={resource} label="recent transactions">
        {({ items }) => !items.length ? <EmptyState>No canonical transactions were found.</EmptyState> : (
          <div className="table-scroll" tabIndex={0} role="region" aria-label="Recent transaction table">
            <table className="data-table">
              <thead>
                <tr><th scope="col">Transaction</th><th scope="col">Operation</th>
                  <th scope="col">Amount{decimals === undefined ? ' (raw units)' : ''}</th>
                  <th scope="col">Severity</th></tr>
              </thead>
              <tbody>
                {items.map((transaction) => {
                  const Icon = operationIcons[transaction.operation];
                  return (
                    <tr key={`${transaction.event_id}:${transaction.revision}`}>
                      <td>
                        <CopyHash value={transaction.tx_hash} label="transaction hash" />
                        <span className="table-meta">{formatUtc(transaction.block_timestamp)} UTC</span>
                      </td>
                      <td><span className="operation"><Icon size={15} aria-hidden="true" />{operationLabels[transaction.operation]}</span></td>
                      <td>
                        <span className="amount font-mono" title={`${transaction.amount_raw} raw units`}>
                          {decimals === undefined ? transaction.amount_raw : formatAmount(transaction.amount_raw, decimals)}
                          {decimals !== undefined && <small>DUSD</small>}
                        </span>
                      </td>
                      <td><SeverityBadge severity={transaction.severity} />
                        <Investigate event={transaction.event_id} revision={transaction.revision} /></td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </DataSection>
    </Panel>
  );
}

export function RecentAlerts({ resource }: { resource: Resource<Page<Alert>> }) {
  return (
    <Panel id="alerts-title" title="Recent alerts" subtitle="Experimental anomaly indicators" action={<Open to="/investigation?view=alerts">All alerts</Open>}>
      <DataSection resource={resource} label="recent alerts">
        {({ items }) => !items.length ? <EmptyState>No active alerts were found.</EmptyState> : (
          <ul className="alert-list">
            {items.map((alert) => (
              <li key={alert.alert_id}>
                <span className={`alert-icon tone-${alert.severity.toLowerCase()}`}>
                  <AlertTriangle size={17} strokeWidth={1.8} aria-hidden="true" />
                </span>
                <div className="alert-description">
                  <strong>{operationLabels[alert.operation]}</strong>
                  <time dateTime={alert.raised_at}>{formatUtc(alert.raised_at)} UTC</time>
                  <Investigate event={alert.event_id} revision={alert.revision} section="audit" />
                </div>
                <SeverityBadge severity={alert.severity} />
                <div className="alert-score font-mono" title="Experimental risk score out of 100">
                  {formatScore(alert.risk_score)}
                </div>
              </li>
            ))}
          </ul>
        )}
      </DataSection>
    </Panel>
  );
}

export function RecentProofs({ resource }: { resource: Resource<Page<Proof>> }) {
  return (
    <Panel id="proofs-title" title="Confirmed audit proofs" subtitle="Original and anchoring transactions" action={<Open to="/blockchain-audit/proofs">All proofs</Open>}>
      <DataSection resource={resource} label="confirmed audit proofs">
        {({ items }) => {
          const canonical = items.filter((proof) => proof.canonical && !proof.anchor_orphaned_at);
          return !canonical.length ? <EmptyState>No confirmed proofs were found.</EmptyState> : (
            <div className="table-scroll" tabIndex={0} role="region" aria-label="Confirmed proof table">
              <table className="data-table">
                <thead><tr><th scope="col">Original transaction</th><th scope="col">On-chain anchor</th>
                  <th scope="col">Status</th></tr></thead>
                <tbody>
                  {canonical.map((proof) => (
                    <tr key={proof.alert_id}>
                      <td>
                        <CopyHash value={proof.original_tx_hash} label="original transaction hash" />
                        <span className="table-meta">Block {formatCount(proof.original_block)}</span>
                      </td>
                      <td>
                        <CopyHash value={proof.anchor_tx_hash} label="anchoring transaction hash" />
                        <span className="table-meta">Block {formatCount(proof.anchor_block)}</span>
                      </td>
                      <td><Badge tone="chain" dot={false}><ShieldCheck size={14} />Anchor confirmed</Badge>
                        <AuditLink alertId={proof.alert_id} className="record-link">Open proof</AuditLink></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          );
        }}
      </DataSection>
    </Panel>
  );
}
