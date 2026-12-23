import { FilterX } from 'lucide-react';
import { useEffect, useState } from 'react';
import { formatUtc, operationLabels } from '../../lib/format';
import type { Snapshot } from './api';
import { FILTER_KEYS, patterns, ranges } from './filters';
import { OPERATIONS, RISKS } from './model';
import type { Risk } from './model';

export const riskLabels: Record<Risk, string> = {
  NORMAL: 'Normal', ELEVATED: 'Elevated', CRITICAL: 'Critical', PENDING: 'Awaiting score',
};

export function TextFilter({ name, label, placeholder, value, list, commit }: {
  name: string; label: string; placeholder: string; value: string; list?: string; commit: (value: string) => void;
}) {
  const [text, setText] = useState(value);
  const trimmed = text.trim();
  const valid = !trimmed || patterns[name].test.test(trimmed);
  useEffect(() => { setText(value); }, [value]);
  useEffect(() => {
    if (!valid || trimmed === value) return;
    const timer = window.setTimeout(() => commit(trimmed), 350);
    return () => window.clearTimeout(timer);
  });
  return (
    <label>{label}
      <input value={text} placeholder={placeholder} list={list} aria-invalid={!valid} spellCheck={false}
        autoComplete="off" onChange={(event) => setText(event.target.value)} />
      {!valid && <small role="alert">{patterns[name].hint}</small>}
    </label>
  );
}

export function NetworkFilters({ params, change, snapshot }: {
  params: URLSearchParams; change: (update: (next: URLSearchParams) => void) => void; snapshot?: Snapshot;
}) {
  const active = FILTER_KEYS.filter((key) => params.has(key)).length;
  const set = (key: string, value: string) => change((next) => { if (value) next.set(key, value); else next.delete(key); });
  const toggle = (key: string, value: string) => change((next) => {
    const values = next.getAll(key);
    next.delete(key);
    (values.includes(value) ? values.filter((item) => item !== value) : [...values, value])
      .forEach((item) => next.append(key, item));
  });
  const text = (name: string, label: string, placeholder: string, list?: string) => (
    <TextFilter name={name} label={label} placeholder={placeholder} list={list}
      value={params.get(name) ?? ''} commit={(value) => set(name, value)} />
  );
  const run = params.get('run') ?? '';
  const runs = snapshot?.runs ?? [];
  return (
    <section className="panel net-filters" aria-label="Network filters">
      <div className="net-filter-grid">
        <label>Time range
          <select value={params.get('range') ?? 'all'} onChange={(event) => change((next) => {
            for (const key of ['range', 'start', 'end']) next.delete(key);
            if (event.target.value !== 'all') next.set('range', event.target.value);
          })}>
            <option value="all">{ranges.all}</option>
            <optgroup label="Before the latest indexed event">
              {(['15m', '1h', '24h', '7d'] as const).map((key) => <option key={key} value={key}>{ranges[key]}</option>)}
            </optgroup>
            <option value="custom">{ranges.custom}</option>
          </select>
        </label>
        {params.get('range') === 'custom' && (['start', 'end'] as const).map((key) => (
          <label key={key}>{key === 'start' ? 'From (UTC)' : 'Before (UTC)'}
            <input type="datetime-local" value={params.get(key) ?? ''} onChange={(event) => set(key, event.target.value)} />
          </label>
        ))}
        {text('wallet', 'Wallet or label', 'actor-01 or 0x…', 'net-wallets')}
        <datalist id="net-wallets">
          {snapshot?.entities.map(({ address, label }) => <option key={address} value={label ?? address}>{label ? address : 'No configured label'}</option>)}
        </datalist>
        {text('tx', 'Transaction hash', '0x…')}
        {text('min', 'Min DUSD', '0')}
        {text('max', 'Max DUSD', 'No limit')}
        <label>Lab or dashboard run
          <select value={run} onChange={(event) => set('run', event.target.value)}>
            <option value="">Any run</option>
            {run && !runs.some(({ run_id }) => run_id === run) && <option value={run}>{run.slice(0, 8)}</option>}
            {runs.map(({ run_id, kind, created_at, events }) => (
              <option key={run_id} value={run_id}>{run_id.slice(0, 8)} · {kind} · {events} · {formatUtc(created_at)} UTC</option>
            ))}
          </select>
        </label>
      </div>
      <div className="net-chips">
        <fieldset><legend>Operation</legend>
          {OPERATIONS.map((value) => (
            <button key={value} type="button" className="net-chip" aria-pressed={params.getAll('operation').includes(value)}
              onClick={() => toggle('operation', value)}>
              <svg className={`net-sample op-${value}`} viewBox="0 0 26 8" aria-hidden="true"><path d="M1,4H25" /></svg>
              {operationLabels[value]}
            </button>
          ))}
        </fieldset>
        <fieldset><legend>Severity</legend>
          {RISKS.map((value) => (
            <button key={value} type="button" className="net-chip" aria-pressed={params.getAll('severity').includes(value)}
              onClick={() => toggle('severity', value)}>
              <span className={`net-dot risk-${value}`} aria-hidden="true" />{riskLabels[value]}
            </button>
          ))}
        </fieldset>
        <button type="button" className="button" disabled={!active}
          onClick={() => change((next) => FILTER_KEYS.forEach((key) => next.delete(key)))}>
          <FilterX size={14} aria-hidden="true" /> Clear filters{active ? ` (${active})` : ''}
        </button>
      </div>
      <p className="net-time-note">
        “Last…” ranges count back from the latest indexed blockchain event
        {snapshot?.latest_event_at && ` (${formatUtc(snapshot.latest_event_at)} UTC)`}, not from the current time.
        {snapshot?.window_start && ` This view starts at ${formatUtc(snapshot.window_start)} UTC.`}
      </p>
    </section>
  );
}
