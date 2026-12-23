import { Box } from 'lucide-react';
import { useMemo } from 'react';
import { BackLink } from '../../components/BackLink';
import { useUrlParams } from '../../lib/navigation';
import { Badge, DataSection, EmptyState, Panel } from '../../components/Monitor';
import { labApi } from './api';
import { CampaignForm, ManualForm } from './LabForms';
import { RecentRuns, RunTracker } from './RunTracker';
import { useLabResource, useLabSubmission } from './useLab';
import { WalletExplorer } from './WalletExplorer';
import './lab.css';

const runId = /^[a-fA-F0-9]{8}-(?:[a-fA-F0-9]{4}-){3}[a-fA-F0-9]{12}$/;

export function TransactionLab() {
  const [params, change] = useUrlParams();
  const walletData = useLabResource(labApi.wallets, 6000);
  const history = useLabResource(labApi.runs, 3000);
  const items = history.data?.items ?? [];
  const selected = params.get('run') ?? items[0]?.run_id ?? '';
  const read = useMemo(() => runId.test(selected)
    ? (signal: AbortSignal) => labApi.run(selected, signal) : null,
  [selected]);
  const run = useLabResource(read, 1200);

  // Links from the network page may suggest a wallet. The forms accept configured wallets only.
  const suggested = params.get('wallet')?.toLowerCase() ?? '';

  function open(id: string, step?: number) {
    change((next) => {
      for (const key of ['step', 'tx']) next.delete(key);
      next.set('run', id);
      if (step !== undefined) next.set('step', String(step));
    });
  }

  const { submit, sending, error } = useLabSubmission((value) => open(value.run_id));
  const busy = [run.data, ...items].some((value) => value?.status === 'RUNNING' || value?.status === 'QUEUED');
  const blocked = sending || busy;
  return (
    <div className="lab">
      <div className="page-intro">
        <div><BackLink /><h1>DeFi Transaction Lab</h1><p>Submit test transactions and follow their path from Anvil to prediction and audit.</p></div>
        <span className="topbar-environment"><Box size={15} aria-hidden="true" />
          {walletData.data ? `Local Anvil · Chain ${walletData.data.chain_id}` : 'Local development'}
        </span>
      </div>
      {(busy || sending) && <p className="lab-hint" role="status">The runner is processing a submission. A single job can run at a time.</p>}
      {error && <p className="lab-error" role="alert">{error}</p>}
      <DataSection resource={walletData} label="test wallets">
        {(data) => <div className="lab-grid">
          <WalletExplorer data={data} suggested={suggested} />
          <ManualForm wallets={data} suggested={suggested} blocked={blocked || Boolean(walletData.error)} submit={submit} />
        </div>}
      </DataSection>
      <div className="lab-grid lab-campaign-grid">
        <CampaignForm blocked={blocked} submit={submit} />
        <DataSection resource={history} label="recent Lab runs">
          {({ items: records }) => <RecentRuns items={records} selected={selected} setSelected={(id) => open(id)} />}
        </DataSection>
      </div>
      {read
        ? <DataSection resource={run} label="execution tracker">
            {(record) => <RunTracker run={record} decimals={walletData.data?.token_decimals}
              step={params.get('step')} tx={params.get('tx')} setStep={(step) => open(record.run_id, step)} />}
          </DataSection>
        : <Panel id="lab-tracker" title="Execution tracker"
            action={selected && <Badge tone="elevated">Invalid run ID</Badge>}>
            <EmptyState>{selected ? 'Select a recent run to view its status.' : 'Submit a manual operation or campaign to view its lifecycle.'}</EmptyState>
          </Panel>}
    </div>
  );
}
