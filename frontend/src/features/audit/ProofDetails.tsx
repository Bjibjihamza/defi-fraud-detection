import { Check, CircleHelp, ShieldCheck } from 'lucide-react';
import { useMemo } from 'react';
import { Link, useLocation, useParams } from 'react-router-dom';
import type { Resource } from '../../api/client';
import { BackLink } from '../../components/BackLink';
import { Badge, CopyHash, EmptyState, LoadingState, Panel, SeverityBadge } from '../../components/Monitor';
import { exactTime, formatAmount, formatCount, formatDuration, formatScore, operationLabels } from '../../lib/format';
import { eventGraphPath, eventPath, here, integrityPath } from '../../lib/navigation';
import { Party, Row } from '../investigation/parts';
import { useLabResource } from '../lab/useLab';
import { auditApi, useDigest, useEvidence, useVerification } from './api';
import type { LiveProof, ProofDetail, Verification } from './api';
import { editableText } from './integrity';
import { Digest, DownloadButton, EvidenceViewer, FilePicker, StateBadge, VERDICTS, VerificationResult } from './parts';

const ALERT_ID = /^0x[0-9a-f]{64}$/;

function Registry({ detail, chain }: { detail: ProofDetail; chain: Resource<LiveProof> }) {
  const { proof } = detail;
  const { data } = chain;
  const waiting = chain.error && !data ? 'Unavailable' : 'Reading';
  const receipt = data?.receipt;
  return (
    <Panel id="aud-anchor" title="Audit anchor transaction" subtitle="Sent by the audit worker. It moves no DUSD and is not a DeFi operation." action={<StateBadge state={proof.state} />}>
      <div className="inv-body">
        {chain.error && <p className="resource-error" role="status">{chain.error}{data ? ' Showing the last chain reading.' : ' Stored values are shown below.'}</p>}
        <dl>
          <Row label="Anchor">{proof.anchor_tx_hash ? <><code>{proof.anchor_tx_hash}</code> <CopyHash value={proof.anchor_tx_hash} label="anchor transaction hash" compact /></> : 'Not submitted'}</Row>
          <Row label="Block">{formatCount(proof.anchor_block)}</Row>
          <Row label="Registry">{detail.registry_address ? <><code>{detail.registry_address}</code> <CopyHash value={detail.registry_address} label="AuditRegistry address" compact /></> : 'Unavailable'}</Row>
          <Row label="Chain ID">{detail.chain_id}{detail.chain_id === 31337 && ' (local Anvil)'}</Row>
          <Row label="Issuer"><CopyHash value={detail.issuer} label="issuer address" /></Row>
          <Row label="Gas used">{formatCount(proof.gas_used)}</Row>
          <Row label="Gas price">{detail.effective_gas_price ? `${formatAmount(detail.effective_gas_price, 9)} gwei` : '—'}</Row>
          <Row label="Gas cost">{detail.gas_cost_wei ? `${formatAmount(detail.gas_cost_wei, 18)} test ETH` : '—'}</Row>
          {detail.last_error && <Row label="Last error">{detail.last_error}{!proof.retryable && ', not retried'}</Row>}
        </dl>
        <h3>Read from the chain now</h3>
        <dl>
          <Row label="Receipt">{!data ? waiting : !receipt ? 'Not found' : <>{receipt.status === 'SUCCESS' ? 'Success (1)' : 'Reverted (0)'}{receipt.matches_record ? ', same block as recorded' : ', different block than recorded'}</>}</Row>
          <Row label="Confirmations">{receipt ? `${formatCount(receipt.additional_confirmations)} blocks after the anchor, ${detail.required_confirmations} required` : !data ? waiting : '—'}</Row>
          <Row label="Registry entry">{!data ? waiting : !data.registry ? 'No entry for this alert' : data.registry.digest_matches_record ? 'Found, same digest as the stored record' : 'Found, but its digest differs from the stored record'}</Row>
          {data?.registry && <Row label="Event identity">{data.registry.event_matches_record ? 'Matches this event' : 'Belongs to another event'}</Row>}
        </dl>
      </div>
    </Panel>
  );
}

function Event({ detail }: { detail: ProofDetail }) {
  const { transaction, proof, labels } = detail;
  const location = useLocation();
  const [source, target] = transaction.operation === 'PAYMENT' ? [transaction.actor, transaction.recipient!]
    : transaction.operation === 'LOAN_ISSUED' ? [transaction.contract_address, transaction.actor] : [transaction.actor, transaction.contract_address];
  return (
    <Panel id="aud-event" title="Original DeFi transaction" subtitle="The financial operation described by the evidence" action={<SeverityBadge severity={proof.severity} />}>
      <div className="inv-body">
        <dl>
          <Row label="Transaction"><code>{transaction.tx_hash}</code> <CopyHash value={transaction.tx_hash} label="original transaction hash" compact /></Row>
          <Row label="Operation">{operationLabels[transaction.operation]}, {formatAmount(transaction.amount_raw, detail.token_decimals)} DUSD</Row>
          <Row label="From → to"><span className="aud-parties"><Party address={source} labels={labels} /> → <Party address={target} labels={labels} /></span></Row>
          <Row label="Block">{formatCount(transaction.block_number)}, log {transaction.log_index}</Row>
          <Row label="Revision">{transaction.revision}, {proof.canonical ? 'canonical' : 'historical'}</Row>
          <Row label="Alert ID"><code>{proof.alert_id}</code> <CopyHash value={proof.alert_id} label="alert identifier" compact /></Row>
          <Row label="Risk score">{formatScore(proof.risk_score)} of 100 (critical from {detail.critical_threshold})</Row>
          <Row label="Model"><code>{detail.model_version}</code></Row>
          {detail.retracted_at && <Row label="Retracted">{exactTime(detail.retracted_at)}</Row>}
        </dl>
        <p className="net-note">An experimental anomaly alert, not proof of fraud. The anchored proof does not show that the prediction was right.</p>
        <div className="inv-actions">
          <Link className="button" state={here(location)} to={eventPath(transaction.event_id, transaction.revision, 'audit')}>Investigate transaction</Link>
          {proof.canonical && <Link className="button" state={here(location)} to={eventGraphPath(transaction.event_id)}>Show in graph</Link>}
        </div>
      </div>
    </Panel>
  );
}

function Timeline({ detail, outcome }: { detail: ProofDetail; outcome: Verification | null }) {
  const stages: [string, string | null, string?][] = [
    ['Critical alert generated', detail.raised_at],
    ['Anchor requested', detail.requested_at],
    ['Evidence prepared', detail.evidence.recorded_at],
    ['Digest calculated', null, 'Its time is not recorded separately. The digest was stored together with the evidence record.'],
    ['Anchor transaction submitted', detail.submitted_at, 'Recorded just before sending.'],
    ['Receipt observed', detail.receipt_observed_at],
    ['Proof confirmed', detail.confirmed_at, detail.required_confirmations ? undefined : 'No further blocks are required on this chain, so it follows the receipt directly.'],
  ];
  let previous: string | null = null;
  return (
    <Panel id="aud-lifecycle" className="inv-wide" title="Audit lifecycle" subtitle="Times stored by the audit worker, in the order they happened">
      <div className="inv-body">
        <ol className="lab-timeline">{stages.map(([label, at, note]) => {
          const elapsed = at && previous ? Date.parse(at) - Date.parse(previous) : null;
          if (at) previous = at;
          return <li key={label} data-stage={label}>
            <span className={`timeline-icon tone-${at ? 'normal' : 'muted'}`}>{at ? <Check size={13} aria-hidden="true" /> : <CircleHelp size={13} aria-hidden="true" />}</span>
            <span>{label}{at && <time dateTime={at}>{exactTime(at)}{elapsed !== null && elapsed >= 0 && ` · ${formatDuration(elapsed)} later`}</time>}{note && <small>{note}</small>}</span>
            <Badge tone={at ? 'normal' : 'muted'}>{at ? 'Recorded' : 'Not recorded'}</Badge>
          </li>;
        })}</ol>
        {detail.anchor_orphaned_at && <p className="inv-caution">The anchor block was replaced at {exactTime(detail.anchor_orphaned_at)}.</p>}
        <h3>Your live verification</h3>
        <ol className="lab-timeline"><li data-stage="Independent verification">
          <span className={`timeline-icon tone-${outcome?.result?.status === 'VERIFIED' ? 'normal' : outcome?.result?.status === 'MISMATCH' ? 'critical' : 'muted'}`}><ShieldCheck size={13} aria-hidden="true" /></span>
          <span>Independent verification{outcome ? <time dateTime={outcome.at}>{exactTime(outcome.at)}</time> : <small>Not performed on this page yet. It is never stored.</small>}</span>
          <Badge tone={outcome?.result?.status === 'VERIFIED' ? 'normal' : outcome?.result?.status === 'MISMATCH' ? 'critical' : 'muted'}>{outcome ? VERDICTS[outcome.result?.status ?? 'UNAVAILABLE'] : 'Not performed'}</Badge>
        </li></ol>
      </div>
    </Panel>
  );
}

function EvidencePanel({ detail, chain, verification }: {
  detail: ProofDetail; chain: Resource<LiveProof>; verification: ReturnType<typeof useVerification>;
}) {
  const { proof, evidence } = detail;
  const location = useLocation();
  const { bytes, error, reload } = useEvidence(evidence.available ? proof.alert_id : null);
  const calculated = useDigest(bytes);
  const text = bytes ? editableText(bytes) : null;
  const { outcome, running, verify } = verification;
  const anchored = chain.data?.registry?.digest;
  return (
    <Panel id="aud-evidence" className="inv-wide" title="Original evidence" subtitle={evidence.size === null ? 'No stored evidence file' : `${formatCount(evidence.size)} bytes, stored off-chain and never changed by this page`}
      action={<Link className="button" state={here(location)} to={integrityPath(proof.alert_id)}>Try to tamper with a copy</Link>}>
      <div className="inv-body aud-evidence">
        <div>
          {!evidence.available ? <EmptyState>{evidence.recorded_at ? 'The recorded evidence file cannot be read.' : 'The evidence has not been prepared yet.'}</EmptyState>
            : error ? <p className="resource-error" role="alert">{error} <button type="button" className="button" onClick={reload}>Try again</button></p>
              : !bytes ? <LoadingState label="Loading evidence" /> : text === null ? <p className="net-note">The stored bytes are not plain text.</p> : <EvidenceViewer text={text} />}
          <div className="inv-actions"><DownloadButton bytes={bytes} name={evidence.file_name ?? 'evidence.json'}>Download exact bytes</DownloadButton></div>
        </div>
        <div className="aud-check">
          <h3>{detail.hash_algorithm} digests</h3>
          <Digest label="Calculated by your browser" value={calculated.digest} against={proof.digest} />
          {calculated.error && <p className="net-note">{calculated.error}</p>}
          <Digest label="Stored with the proof" value={proof.digest} />
          <Digest label="Read from AuditRegistry" value={anchored} against={proof.digest} />
          <h3>Verify</h3>
          <p className="net-note">The server hashes the exact bytes you send and compares them with the registry. It stores nothing and sends no transaction.</p>
          <div className="inv-actions">
            <button type="button" className="button aud-primary" disabled={!bytes || running} onClick={() => bytes && void verify(bytes, 'Original evidence')}><ShieldCheck size={14} aria-hidden="true" /> Verify original</button>
            <FilePicker label="Verify a local file" accept={(file, name) => void verify(file, `Local file “${name}”`)} />
          </div>
          <VerificationResult outcome={outcome} running={running} empty="Not verified on this page yet." />
        </div>
      </div>
    </Panel>
  );
}

export function ProofDetails() {
  const { alertId = '' } = useParams();
  const valid = ALERT_ID.test(alertId);
  const readDetail = useMemo(() => valid ? (signal: AbortSignal) => auditApi.detail(alertId, signal) : null, [alertId, valid]);
  const readChain = useMemo(() => valid ? (signal: AbortSignal) => auditApi.chain(alertId, signal) : null, [alertId, valid]);
  const { data: detail, error } = useLabResource(readDetail, 10_000);
  const chain = useLabResource(readChain, 15_000);
  const verification = useVerification(valid ? alertId : null);
  if (!detail) return <><BackLink fallback="/blockchain-audit/proofs" /><div className="panel inv-waiting">
    {!valid ? <EmptyState>This link does not contain a valid alert identifier.</EmptyState>
      : error ? <p className="resource-error" role="alert">{error}</p> : <LoadingState label="Loading proof" lines={5} />}</div></>;
  return (
    <>
      <BackLink fallback="/blockchain-audit/proofs" />
      {error && <p className="resource-error" role="alert">{error} The page shows the last data received.</p>}
      <div className="inv-grid">
        <EvidencePanel key={alertId} detail={detail} chain={chain} verification={verification} />
        <Event detail={detail} /><Registry detail={detail} chain={chain} />
        <Timeline detail={detail} outcome={verification.outcome} />
      </div>
    </>
  );
}
