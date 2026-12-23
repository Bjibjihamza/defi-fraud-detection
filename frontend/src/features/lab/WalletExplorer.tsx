import { useMemo, useState } from 'react';
import { Link, useLocation } from 'react-router-dom';
import { Box, Wallet } from 'lucide-react';
import { Badge, CopyHash, DataSection, EmptyState, Panel, SeverityBadge } from '../../components/Monitor';
import { formatAmount, formatCount, formatUtc, operationLabels } from '../../lib/format';
import { eventPath, here } from '../../lib/navigation';
import { labApi } from './api';
import type { Wallets } from './api';
import { useLabResource } from './useLab';

export function WalletExplorer({ data, suggested }: { data: Wallets; suggested: string }) {
  const [selected, setSelected] = useState(suggested);
  const [offset, setOffset] = useState(0);
  const location = useLocation();
  const current = data.wallets.find(({ address }) => address === selected) ?? data.wallets[0];
  const read = useMemo(() => current ? (signal: AbortSignal) => labApi.wallet(current.address, offset, signal) : null,
    [current?.address, offset]);
  const detail = useLabResource(read);
  const amount = (raw: string) => formatAmount(raw, data.token_decimals);

  return (
    <Panel id="lab-wallets" title="Wallet Explorer" subtitle={`On-chain balances at block ${formatCount(data.block_number)}`}>
      <div className="lab-wallet-body">
        <div className="lab-wallets" role="group" aria-label="Test wallets">
          {data.wallets.map((item) => (
            <button type="button" key={item.address} className="lab-wallet"
              aria-pressed={current?.address === item.address} onClick={() => { setSelected(item.address); setOffset(0); }}>
              <Wallet size={15} aria-hidden="true" />
              <span>{item.id}<strong>{amount(item.token_balance_raw)} {data.token_symbol}</strong></span>
            </button>
          ))}
        </div>
        {current && (
          <>
            <dl className="lab-wallet-summary">
              <div><dt>Wallet address</dt><dd>
                <code>{current.address}</code>
                <CopyHash value={current.address} label="wallet address" compact />
              </dd></div>
              <div><dt>Native balance</dt><dd>{formatAmount(current.eth_balance_wei, 18)} ETH</dd></div>
            </dl>
            <DataSection resource={detail} label="wallet history and active loans">
              {(value) => (
                <>
                  <div className="lab-detail-header"><h3>Active loans</h3><Badge tone="chain" dot={false}>{value.loans.length}</Badge></div>
                  {value.loans.length ? (
                    <ul className="lab-loans">
                      {value.loans.map((loan) => <li key={loan.loan_id}>
                        <span>Loan #{loan.loan_id}</span>
                        <strong>{amount(loan.outstanding_raw)} DUSD due</strong>
                        <span>{amount(loan.principal_raw)} principal</span>
                      </li>)}
                    </ul>
                  ) : <p className="lab-hint">This wallet has no outstanding loans.</p>}
                  <div className="lab-detail-header"><h3>Transaction history</h3><span>{formatCount(value.total)} canonical</span></div>
                  {value.transactions.length ? (
                    <div className="table-scroll lab-history" tabIndex={0} role="region" aria-label="Wallet transactions">
                      <table className="data-table">
                        <thead><tr><th scope="col">Transaction</th><th scope="col">Operation</th><th scope="col">DUSD</th><th scope="col">Severity</th></tr></thead>
                        <tbody>{value.transactions.map((tx) => <tr key={tx.event_id}>
                          <td><CopyHash value={tx.tx_hash} label="wallet transaction hash" /><time className="table-meta" dateTime={tx.block_timestamp}>{formatUtc(tx.block_timestamp)} UTC</time></td>
                          <td>{operationLabels[tx.operation]}</td>
                          <td className="font-mono">{amount(tx.amount_raw)}</td>
                          <td><SeverityBadge severity={tx.severity} />
                            <Link className="record-link" state={here(location)} to={eventPath(tx.event_id, tx.revision)} aria-label={`Investigate transaction ${tx.tx_hash}`}>Investigate</Link></td>
                        </tr>)}</tbody>
                      </table>
                    </div>
                  ) : <EmptyState>This wallet has no indexed transactions.</EmptyState>}
                  <div className="lab-pagination">
                    <button className="button" type="button" disabled={!offset} onClick={() => setOffset(Math.max(0, offset - value.limit))}>Previous</button>
                    <button className="button" type="button" disabled={offset + value.limit >= value.total}
                      onClick={() => setOffset(offset + value.limit)}>Next</button>
                  </div>
                </>
              )}
            </DataSection>
          </>
        )}
        <details className="lab-contracts">
          <summary><Box size={15} aria-hidden="true" /> Deployed contracts</summary>
          <ul>{data.contracts.map((contract) => <li key={contract.address}>
            <span>{contract.name}</span><CopyHash value={contract.address} label={`${contract.name} contract address`} />
          </li>)}</ul>
        </details>
      </div>
    </Panel>
  );
}
