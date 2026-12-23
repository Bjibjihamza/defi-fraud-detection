import { RotateCcw, ShieldCheck } from 'lucide-react';
import { useEffect, useMemo, useState } from 'react';
import { Link, useLocation } from 'react-router-dom';
import { BackLink } from '../../components/BackLink';
import { here, proofPath, useUrlParams } from '../../lib/navigation';
import { EmptyState, LoadingState, Panel } from '../../components/Monitor';
import { formatAmount, formatCount, formatScore, formatUtc, operationLabels } from '../../lib/format';
import { useLabResource } from '../lab/useLab';
import { auditApi, useDigest, useEvidence, useVerification } from './api';
import type { Bytes } from './api';
import {
  EDITABLE, MAX_EVIDENCE, changedFields, compareBytes, editableText, nextDigit, readField, writeField,
} from './integrity';
import type { EditableField } from './integrity';
import { BitGrid, Digest, DownloadButton, FilePicker, VerificationResult } from './parts';

const readProofs = (signal: AbortSignal) => auditApi.proofs('limit=100&state=CONFIRMED&sort=confirmed', signal);
const encode = (text: string): Bytes => new TextEncoder().encode(text);

function Excerpt({ label, bytes, start, end }: { label: string; bytes: Bytes; start: number; end: number }) {
  const show = (from: number, to: number) => new TextDecoder().decode(bytes.subarray(from, to))
    .replace(/\n/g, '↵').replace(/\r/g, '␍').replace(/\t/g, '⇥').replace(/ /g, '␠');
  const from = Math.max(0, start - 36);
  const stop = Math.min(end, start + 160);
  return (
    <div className="aud-excerpt"><small>{label}: {formatCount(bytes.length)} bytes</small>
      <code>{from > 0 && '…'}{show(from, start)}<mark>{stop > start ? show(start, stop) : '∅'}</mark>{stop < end && '…'}{show(end, Math.min(bytes.length, end + 36))}{end + 36 < bytes.length && '…'}</code></div>
  );
}

function Comparison({ original, candidate, digests, anchored }: {
  original: Bytes; candidate: Bytes; digests: { original?: string; candidate?: string }; anchored?: string | null;
}) {
  const bytes = useMemo(() => compareBytes(original, candidate), [original, candidate]);
  const fields = useMemo(() => {
    const [first, second] = [editableText(original), editableText(candidate)];
    return first === null || second === null ? null : changedFields(first, second);
  }, [original, candidate]);
  return (
    <Panel id="aud-compare" title="Comparison" subtitle="Calculated in your browser from the actual bytes">
      <div className="inv-body">
        <div className="aud-pair">
          <Digest label="Original SHA-256" value={digests.original} />
          <Digest label="Copy SHA-256" value={digests.candidate} against={digests.original} />
          <Digest label="Anchored SHA-256" value={anchored} against={digests.original} />
        </div>
        {digests.original && digests.candidate && <BitGrid first={digests.original} second={digests.candidate} />}
        <p className="inv-text">SHA-256 spreads any change across the whole digest. Even one changed character usually flips about half of the 256 bits, so the number of different bits says nothing about how large the change was.</p>
        <h3>What changed</h3>
        {bytes.equal ? <p className="net-note" data-change="none">The copy is byte for byte identical to the original.</p> : (
          <>
            {fields === null ? <p className="net-note" data-change="invalid">The copy is not valid JSON, so fields cannot be compared.</p>
              : !fields.length ? <p className="net-note" data-change="bytes">No JSON value changed, only the way it is written. The bytes differ, so the digest differs too.</p>
                : <div className="table-scroll"><table className="data-table" data-change="fields"><thead><tr><th scope="col">Field</th><th scope="col">Original</th><th scope="col">Copy</th></tr></thead>
                  <tbody>{fields.map(({ path, before, after }) => <tr key={path}><td><code>{path}</code></td><td><code>{before ?? 'absent'}</code></td><td><code><mark>{after ?? 'removed'}</mark></code></td></tr>)}</tbody></table></div>}
            <div className="aud-pair is-two"><Excerpt label="Original" bytes={original} start={bytes.start} end={bytes.firstEnd} />
              <Excerpt label="Copy" bytes={candidate} start={bytes.start} end={bytes.secondEnd} /></div>
          </>
        )}
      </div>
    </Panel>
  );
}

function Bench({ alertId, original }: { alertId: string; original: Bytes }) {
  const [candidate, setCandidate] = useState<Bytes>(() => original.slice());
  const [field, setField] = useState<EditableField>('amount_raw');
  const [value, setValue] = useState('');
  const [message, setMessage] = useState('');
  const first = useVerification(alertId);
  const second = useVerification(alertId);
  const originalDigest = useDigest(original);
  const candidateDigest = useDigest(candidate);
  const text = useMemo(() => editableText(candidate), [candidate]);
  const current = text === null ? null : readField(text, field);
  const unchanged = compareBytes(original, candidate).equal;
  const oversized = candidate.length > MAX_EVIDENCE;
  useEffect(() => { setValue(current ?? ''); }, [current, field]);

  function replace(bytes: Bytes) {
    setCandidate(bytes);
    setMessage('');
    second.clear(); // An earlier result says nothing about these bytes.
  }
  function edit(name: EditableField, next: string) {
    const changed = text === null ? null : writeField(text, name, next);
    if (changed === null) setMessage(`“${EDITABLE[name]}” cannot be set to this value in the current copy.`);
    else replace(encode(changed));
  }
  const amount = text === null ? null : readField(text, 'amount_raw');
  const anchored = second.outcome?.result?.registry_digest ?? first.outcome?.result?.registry_digest;
  const file = alertId.slice(2);
  return (
    <>
      <div className="inv-grid">
        <Panel id="aud-original" title="1. Original evidence" subtitle={`${formatCount(original.length)} bytes, read only`}>
          <div className="inv-body">
            <Digest label="Original SHA-256" value={originalDigest.digest} />
            {originalDigest.error && <p className="net-note">{originalDigest.error}</p>}
            <div className="inv-actions">
              <button type="button" className="button aud-primary" disabled={first.running} onClick={() => void first.verify(original, 'Original evidence')}><ShieldCheck size={14} aria-hidden="true" /> Verify original</button>
              <DownloadButton bytes={original} name={`${file}.json`}>Download original</DownloadButton>
            </div>
            <VerificationResult outcome={first.outcome} running={first.running} empty="The original has not been verified here yet." />
          </div>
        </Panel>
        <Panel id="aud-copy" title="2. Your copy" subtitle={`${formatCount(candidate.length)} bytes, ${unchanged ? 'identical to the original' : 'modified'}. It exists only in this browser tab.`}>
          <div className="inv-body">
            <Digest label="Copy SHA-256" value={candidateDigest.digest} against={originalDigest.digest} />
            <div className="inv-actions">
              <button type="button" className="button aud-primary" disabled={second.running || oversized || !candidate.length} onClick={() => void second.verify(candidate, unchanged ? 'Unmodified copy' : 'Modified copy')}><ShieldCheck size={14} aria-hidden="true" /> Verify modified copy</button>
              <button type="button" className="button" disabled={unchanged} onClick={() => replace(original.slice())}><RotateCcw size={14} aria-hidden="true" /> Restore original</button>
              <DownloadButton bytes={candidate} name={`${file}-copy.json`}>Download modified copy</DownloadButton>
            </div>
            {oversized && <p className="inv-caution" role="alert">The copy is larger than the 64 KiB limit and cannot be verified.</p>}
            {!candidate.length && <p className="inv-caution" role="alert">The copy is empty and cannot be verified.</p>}
            <VerificationResult outcome={second.outcome} running={second.running} empty="These bytes have not been verified yet." />
          </div>
        </Panel>
        <Panel id="aud-modify" className="inv-wide" title="3. Modify the copy" subtitle="Each control changes only the characters it names">
          <div className="inv-body">
            <form className="aud-edit" onSubmit={(event) => { event.preventDefault(); edit(field, value); }}>
              <label>Field<select value={field} onChange={(event) => setField(event.target.value as EditableField)}>
                {(Object.keys(EDITABLE) as EditableField[]).map((key) => <option key={key} value={key}>{EDITABLE[key]}</option>)}</select></label>
              <label>New value<input value={value} spellCheck={false} autoComplete="off" disabled={current === null} onChange={(event) => setValue(event.target.value)} /></label>
              <button type="submit" className="button" disabled={current === null || value === current}>Apply value</button>
            </form>
            <div className="inv-actions">
              <button type="button" className="button" disabled={!amount} onClick={() => amount && edit('amount_raw', nextDigit(amount))}>Change one amount digit</button>
              <button type="button" className="button" disabled={text === null} onClick={() => text !== null && replace(encode(`${text} `))}>Add a space</button>
              <button type="button" className="button" disabled={!text || !/\s$/.test(text)} onClick={() => text && replace(encode(text.slice(0, -1)))}>Remove last whitespace</button>
              <FilePicker label="Load a local file as the copy" accept={(bytes) => replace(bytes)} />
            </div>
            {message && <p className="inv-caution" role="alert">{message}</p>}
            {text === null ? <p className="net-note">This file is not plain UTF-8 text with simple line breaks, so it cannot be edited here without changing it. It can still be verified.</p>
              : <label className="aud-raw">Raw text of the copy<textarea value={text} rows={8} spellCheck={false} onChange={(event) => replace(encode(event.target.value))} /></label>}
          </div>
        </Panel>
      </div>
      <Comparison original={original} candidate={candidate} digests={{ original: originalDigest.digest, candidate: candidateDigest.digest }} anchored={anchored} />
    </>
  );
}

export function IntegrityLab() {
  const location = useLocation();
  const [params, change] = useUrlParams();
  const { data, error } = useLabResource(readProofs, 30_000);
  const wanted = params.get('alert') ?? '';
  const alertId = /^0x[0-9a-f]{64}$/.test(wanted) ? wanted : null;
  const evidence = useEvidence(alertId);
  const known = data?.items.some((item) => item.alert_id === alertId);
  return (
    <>
      <BackLink />
      <section className="panel aud-choose" aria-label="Proof selection">
        <label>Confirmed proof
          <select value={alertId ?? ''} disabled={!data} onChange={(event) => change((next) => { if (event.target.value) next.set('alert', event.target.value); else next.delete('alert'); }, false)}>
            <option value="">{data ? 'Select a proof' : error ? 'Proofs unavailable' : 'Loading proofs'}</option>
            {alertId && !known && <option value={alertId}>{alertId.slice(0, 12)}…</option>}
            {data?.items.map((item) => <option key={item.alert_id} value={item.alert_id}>
              {operationLabels[item.operation]} · {formatAmount(item.amount_raw, data.token_decimals)} DUSD · score {formatScore(item.risk_score)} · {formatUtc(item.confirmed_at)} UTC · {item.alert_id.slice(0, 10)}</option>)}
          </select></label>
        {alertId && <Link className="button" to={proofPath(alertId)} state={here(location)}>Open proof details</Link>}
        <p className="net-note">Experiments use a copy in this browser tab. Stored evidence, database records and the registry stay unchanged, and no transaction is sent.</p>
      </section>
      {error && !data && <p className="resource-error" role="alert">{error}</p>}
      {!alertId ? <div className="panel inv-waiting"><EmptyState>{wanted ? 'This link does not contain a valid alert identifier.' : 'Select a confirmed proof to load an exact copy of its evidence.'}</EmptyState></div>
        : evidence.error ? <p className="resource-error" role="alert">{evidence.error} <button type="button" className="button" onClick={evidence.reload}>Try again</button></p>
          : !evidence.bytes ? <div className="panel inv-waiting"><LoadingState label="Loading evidence" /></div>
            : <Bench key={alertId} alertId={alertId} original={evidence.bytes} />}
    </>
  );
}
