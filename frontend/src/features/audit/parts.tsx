import { CircleAlert, CircleHelp, Clock, Download, ShieldCheck, ShieldX } from 'lucide-react';
import { useRef, useState } from 'react';
import type { ReactNode } from 'react';
import { Badge, CopyHash } from '../../components/Monitor';
import type { Tone } from '../../components/Monitor';
import { exactTime, formatCount } from '../../lib/format';
import { Row } from '../investigation/parts';
import type { AnchorState, Bytes, Verification, VerifierResult } from './api';
import { MAX_EVIDENCE, compareDigests, formatJson, jsonFields } from './integrity';

export const ANCHOR_STATES: Record<AnchorState, readonly [string, Tone]> = {
  CONFIRMED: ['Anchor confirmed', 'chain'], SUBMITTED: ['Anchor submitted', 'muted'], PENDING: ['Anchor pending', 'muted'],
  FAILED: ['Anchor failed', 'critical'], CONFLICT: ['Conflict', 'critical'], ANCHOR_ORPHANED: ['Anchor orphaned', 'elevated'],
};
export function StateBadge({ state }: { state: AnchorState }) {
  return <Badge tone={ANCHOR_STATES[state][1]}>{ANCHOR_STATES[state][0]}</Badge>;
}

export function Digest({ label, value, against }: { label: string; value?: string | null; against?: string | null }) {
  return (
    <div className="aud-digest" data-digest={label}>
      <span>{label}{value && <CopyHash value={value} label={label} compact />}</span>
      {value ? <code aria-label={value}>{Array.from(value).map((character, index) =>
        against && index > 1 && character !== against[index] ? <mark key={index}>{character}</mark> : character)}</code>
        : <code className="text-dim">Not available</code>}
    </div>
  );
}

const outcomes: Record<VerifierResult['status'], readonly [string, string, string, typeof ShieldCheck]> = {
  VERIFIED: ['Verified', 'normal', 'These exact bytes match the digest anchored in the AuditRegistry, and the alert and event identities match.', ShieldCheck],
  MISMATCH: ['Mismatch', 'critical', 'These bytes are not the evidence that was anchored.', ShieldX],
  PENDING: ['Pending', 'elevated', 'The anchor is not confirmed yet, so nothing can be verified.', Clock],
  MISSING: ['No proof on chain', 'elevated', 'The registry has no entry for this alert, so nothing can be verified.', CircleHelp],
  UNAVAILABLE: ['Not verified', 'elevated', 'The registry could not be read, or its records disagree. This is not a verification result.', CircleAlert],
};

export const VERDICTS = Object.fromEntries(Object.entries(outcomes).map(([key, [title]]) => [key, title])) as Record<VerifierResult['status'], string>;

export function VerificationResult({ outcome, running, empty }: { outcome: Verification | null; running: boolean; empty: string }) {
  if (running) return <p className="aud-result tone-muted" role="status">Reading the AuditRegistry…</p>;
  if (!outcome) return <p className="aud-result tone-muted" data-status="NONE">{empty}</p>;
  const { result, error, source, at, size } = outcome;
  if (!result) return <div className="aud-result tone-elevated" role="alert" data-status="ERROR"><strong><CircleAlert size={18} aria-hidden="true" /> Not verified</strong><p>{error}</p></div>;
  const [title, tone, text, Icon] = outcomes[result.status];
  return (
    <div className={`aud-result tone-${tone}`} role="status" data-status={result.status}>
      <strong><Icon size={18} aria-hidden="true" /> {title}</strong>
      <p>{text}</p>
      <Digest label="Calculated SHA-256" value={result.file_digest} against={result.registry_digest} />
      <Digest label="Anchored SHA-256" value={result.registry_digest} />
      <small>{source}, {formatCount(size)} bytes. Checked by you at {exactTime(at)} (this computer’s clock)
        {result.anchor_block !== null && `, against anchor block ${result.anchor_block}`}.{result.reason && ` Reason: ${result.reason}.`}</small>
    </div>
  );
}

export function BitGrid({ first, second }: { first: string; second: string }) {
  const { differs, distance, percent, equal } = compareDigests(first, second);
  return (
    <div className="aud-bits">
      <dl>
        <div data-stat="Differing bits"><dt>Differing bits</dt><dd>{distance} of 256</dd></div>
        <div data-stat="Difference"><dt>Difference</dt><dd>{percent.toFixed(1)}%</dd></div>
        <div data-stat="Digests"><dt>Digests</dt><dd>{equal ? 'Identical' : 'Different'}</dd></div>
      </dl>
      <div className="aud-grid" role="img" aria-label={`${distance} of 256 digest bits differ`}>
        {differs.map((differ, index) => <i key={index} className={differ ? 'is-different' : ''} title={`Bit ${index}: ${differ ? 'different' : 'same'}`} />)}
      </div>
      <p className="net-note"><i className="aud-key" /> Same bit <i className="aud-key is-different" /> Different bit. Read left to right, from the first hexadecimal digit.</p>
    </div>
  );
}

export function download(bytes: Bytes, name: string) {
  const url = URL.createObjectURL(new Blob([bytes], { type: 'application/octet-stream' }));
  const link = document.createElement('a');
  link.href = url;
  link.download = name;
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export function DownloadButton({ bytes, name, children }: { bytes?: Bytes; name: string; children: ReactNode }) {
  return <button type="button" className="button" disabled={!bytes} onClick={() => bytes && download(bytes, name)}>
    <Download size={14} aria-hidden="true" /> {children}</button>;
}

/** Reads one local file into memory. The name is shown as text and nothing is stored. */
export function FilePicker({ label, accept }: { label: string; accept: (bytes: Bytes, name: string) => void }) {
  const input = useRef<HTMLInputElement>(null);
  const [error, setError] = useState('');
  async function read(file: File | undefined) {
    if (input.current) input.current.value = '';
    if (!file) return;
    if (!file.size) return setError('The file is empty.');
    if (file.size > MAX_EVIDENCE) return setError('The file is larger than the 64 KiB limit.');
    setError('');
    try {
      accept(new Uint8Array(await file.arrayBuffer()), file.name);
    } catch {
      setError('The file could not be read.');
    }
  }
  return (
    <span className="aud-file">
      <label className="button">{label}
        <input ref={input} type="file" onChange={(event) => void read(event.target.files?.[0])} /></label>
      {error && <small role="alert">{error}</small>}
    </span>
  );
}

const views = { fields: 'Fields', formatted: 'Formatted', exact: 'Exact text' } as const;

export function EvidenceViewer({ text }: { text: string }) {
  const [view, setView] = useState<keyof typeof views>('fields');
  const fields = jsonFields(text);
  const formatted = formatJson(text);
  return (
    <div className="aud-viewer">
      <div className="segmented" role="group" aria-label="Evidence view">
        {(Object.keys(views) as (keyof typeof views)[]).map((key) => (
          <button key={key} type="button" aria-pressed={view === key} onClick={() => setView(key)}>{views[key]}</button>
        ))}
      </div>
      {view !== 'exact' && !formatted ? <p className="net-note">This text is not valid JSON.</p>
        : view === 'fields' ? <dl className="aud-fields">{fields?.map(({ path, value }) => <Row key={path} label={path}><code>{value}</code></Row>)}</dl>
          : <pre tabIndex={0} aria-label="Evidence text">{view === 'formatted' ? formatted : text}</pre>}
      <p className="net-note">{view === 'exact' ? 'The stored characters. The final line break is part of the hashed bytes.'
        : 'For reading only. Hashing and downloads always use the exact stored bytes.'}</p>
    </div>
  );
}
