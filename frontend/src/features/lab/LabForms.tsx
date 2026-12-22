import { useMemo, useState } from 'react';
import type { FormEvent } from 'react';
import { ArrowRight, FlaskConical } from 'lucide-react';
import type { Operation } from '../../api/types';
import { Panel } from '../../components/Monitor';
import { formatAmount, operationLabels } from '../../lib/format';
import { labApi, scenarios } from './api';
import type { LabRequest, Scenario, Wallets } from './api';
import { useLabResource } from './useLab';

interface FormProps {
  blocked: boolean;
  submit: (request: LabRequest) => Promise<void>;
}

export function ManualForm({ wallets, suggested, blocked, submit }: FormProps & { wallets: Wallets; suggested: string }) {
  const suggestedRole = wallets.wallets.find(({ address }) => address === suggested)?.role;
  const [wallet, setWallet] = useState(suggestedRole === 'actor' ? suggested : '');
  const [operation, setOperation] = useState<Operation>('PAYMENT');
  const [recipient, setRecipient] = useState(suggestedRole === 'recipient' ? suggested : '');
  const [loanId, setLoanId] = useState('');
  const [amount, setAmount] = useState('');
  const actors = wallets.wallets.filter(({ role }) => role === 'actor');
  const actor = actors.find(({ address }) => address === wallet) ?? actors[0];
  const isPayment = operation === 'PAYMENT';
  const isRepayment = operation === 'LOAN_REPAID';
  const read = useMemo(() => actor && isRepayment
    ? (signal: AbortSignal) => labApi.wallet(actor.address, 0, signal) : null,
  [actor?.address, isRepayment]);
  const detail = useLabResource(read);
  const loans = detail.data?.loans ?? [];
  const selectedLoan = loans.find((loan) => loan.loan_id === loanId);
  const decimals = wallets.token_decimals;
  const hasRecipients = wallets.wallets.some((item) => item.address !== actor?.address);

  function send(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!actor || blocked) return;
    void submit({
      kind: 'manual', operation, actor: actor.address, amount: amount.trim(),
      ...(isPayment ? { recipient } : {}),
      ...(isRepayment ? { loan_id: loanId } : {}),
    });
  }

  return (
    <Panel id="lab-manual" title="Manual operation" subtitle="Execute against the deployed DeFi platform">
      <form className="lab-form" onSubmit={send}>
        <fieldset disabled={blocked}>
          <label>Operation
            <select value={operation} onChange={(event) => {
              setOperation(event.target.value as Operation);
              setLoanId('');
            }}>
              <option value="PAYMENT">Payment</option>
              <option value="LOAN_ISSUED">Loan issuance</option>
              <option value="LOAN_REPAID">Loan repayment</option>
            </select>
          </label>
          <label>Signing wallet
            <select value={actor?.address ?? ''} onChange={(event) => {
              setWallet(event.target.value);
              setRecipient('');
              setLoanId('');
            }} required>
              {actors.map((item) => <option key={item.address} value={item.address}>{item.id}</option>)}
            </select>
          </label>
          {actor && <p className="lab-hint">Available DUSD <strong>{formatAmount(actor.token_balance_raw, decimals)}</strong></p>}
          {isPayment && <label>Recipient
            <select value={recipient} required onChange={(event) => setRecipient(event.target.value)}>
              <option value="">{hasRecipients ? 'Select a test recipient' : 'No recipients available'}</option>
              {wallets.wallets.filter((item) => item.address !== actor?.address).map((item) => (
                <option key={item.address} value={item.address}>{item.id}</option>
              ))}
            </select>
          </label>}
          {isRepayment && <label>Active loan
            <select value={loanId} required onChange={(event) => setLoanId(event.target.value)}>
              <option value="">{detail.error ? 'Loans unavailable' : !detail.data ? 'Loading loans' : loans.length ? 'Select a loan' : 'No active loans'}</option>
              {loans.map((loan) => <option key={loan.loan_id} value={loan.loan_id}>
                Loan #{loan.loan_id} · {formatAmount(loan.outstanding_raw, decimals)} DUSD due
              </option>)}
            </select>
          </label>}
          <label>Amount (DUSD)
            <input required value={amount} onChange={(event) => setAmount(event.target.value)}
              inputMode="decimal" placeholder="0.00" maxLength={334} pattern="(0|[1-9][0-9]*)(\.[0-9]+)?" />
          </label>
          {selectedLoan && <button type="button" className="button" onClick={() =>
            setAmount(formatAmount(selectedLoan.outstanding_raw, decimals).replaceAll(',', ''))}>
            Use outstanding amount
          </button>}
          {operation === 'LOAN_ISSUED' && <p className="lab-hint">
            Loan limit <strong>{formatAmount(wallets.loan_limit_raw, decimals)} DUSD</strong>
          </p>}
          <button type="submit" className="button lab-primary" disabled={!actor || (isRepayment && !selectedLoan)}>
            Submit operation <ArrowRight size={15} aria-hidden="true" />
          </button>
        </fieldset>
      </form>
    </Panel>
  );
}

export function CampaignForm({ blocked, submit }: FormProps) {
  const [selected, setSelected] = useState<Scenario[]>(['S1']);
  const [count, setCount] = useState(3);
  const [seed, setSeed] = useState(42);
  const [pace, setPace] = useState(100);
  const [delay, setDelay] = useState(0);
  const planned = count * selected.reduce((sum, scenario) => sum + (scenario === 'S5' ? 3 : 1), 0);
  const minimum = selected.includes('S4') ? 3 : selected.some((value) => value === 'S3' || value === 'S6') ? 2 : 1;
  const valid = count >= minimum && count <= 8 && planned > 0 && planned <= 32;

  function start(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!blocked && valid) void submit({
      kind: 'campaign', scenarios: [...selected].sort(), count, seed, pace_percent: pace, delay_ms: delay,
    });
  }

  return (
    <Panel id="lab-builder" title="Scenario Builder" subtitle="Combine scenarios into a reproducible campaign">
      <form className="lab-form" onSubmit={start}>
        <fieldset disabled={blocked}>
          <div className="scenario-grid">
            {(Object.keys(scenarios) as Scenario[]).map((scenario) => (
              <label key={scenario} className="scenario-option">
                <input type="checkbox" checked={selected.includes(scenario)} onChange={(event) =>
                  setSelected(event.target.checked ? [...selected, scenario] : selected.filter((item) => item !== scenario))
                } />
                <span>{scenarios[scenario]}</span>
              </label>
            ))}
          </div>
          <div className="lab-input-grid">
            <label>Count per scenario
              <input type="number" required min={minimum} max={8} value={count}
                onChange={(event) => setCount(event.target.valueAsNumber || 0)} />
            </label>
            <label>Seed
              <input type="number" required min={0} max={2147483647} value={seed}
                onChange={(event) => setSeed(event.target.valueAsNumber || 0)} />
            </label>
            <label>Block interval (%)
              <input type="number" required min={50} max={200} value={pace}
                onChange={(event) => setPace(event.target.valueAsNumber || 0)} />
            </label>
            <label>Wall delay (ms)
              <input type="number" required min={0} max={500} value={delay}
                onChange={(event) => setDelay(event.target.valueAsNumber || 0)} />
            </label>
          </div>
          <p className="lab-hint">{planned} planned transactions · max 32. Each normal loan cycle sends three operations.</p>
          <button type="submit" className="button lab-primary" disabled={!valid}>
            <FlaskConical size={16} aria-hidden="true" /> Launch campaign
          </button>
        </fieldset>
      </form>
    </Panel>
  );
}

export function runLabel(request: LabRequest) {
  if (request.kind === 'manual') return operationLabels[request.operation];
  return request.scenarios.map((scenario) => scenarios[scenario]).join(' + ');
}
