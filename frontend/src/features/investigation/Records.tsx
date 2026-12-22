import { ArrowDown, ArrowUp, ArrowUpDown, FilterX } from 'lucide-react';
import { useMemo, useState } from 'react';
import type { ReactNode } from 'react';
import { Link, useLocation, useSearchParams } from 'react-router-dom';
import { monitoringApi } from '../../api/client';
import type { Operation } from '../../api/types';
import { Badge, CopyHash, EmptyState, LoadingState, SeverityBadge } from '../../components/Monitor';
import { formatAmount, formatCount, formatUtc, operationLabels } from '../../lib/format';
import { useLabResource } from '../lab/useLab';
import { readNetwork } from '../network/api';
import { OPERATIONS, RISKS } from '../network/model';
import { TextFilter, riskLabels } from '../network/NetworkFilters';
import { investigationApi, useRetained } from './api';
import type { EventRecord, Records } from './api';
import { AUDIT, FILTER_KEYS, PAGE_SIZE, SORTS, pageOf, sortOf, toQuery, viewOf } from './model';
import type { Sort } from './model';
import { AuditBadge, Party, ScoreBar, eventPath, here } from './parts';

type Change = (update: (next: URLSearchParams) => void, keepPage?: boolean) => void;

function Filters({ params, change }: { params: URLSearchParams; change: Change }) {
  // One tiny graph response already lists the recorded runs and configured labels.
  const read = useMemo(() => (signal: AbortSignal) => readNetwork('limit=1', signal), []);
  const network = useLabResource(read, 60_000).data;
  const active = FILTER_KEYS.filter((key) => params.has(key)).length;
  const [cleared, setCleared] = useState(0); // Remounts the inputs, which may hold invalid text.
  const alerts = viewOf(params) === 'alerts';
  const set = (key: string, value: string) => change((next) => { if (value) next.set(key, value); else next.delete(key); });
  const toggle = (key: string, value: string) => change((next) => {
    const values = next.getAll(key);
    next.delete(key);
    (values.includes(value) ? values.filter((item) => item !== value) : [...values, value]).forEach((item) => next.append(key, item));
  });
  const text = (key: string, name: string, label: string, placeholder: string, list?: string) => (
    <TextFilter key={`${key}-${cleared}`} name={name} label={label} placeholder={placeholder} list={list} value={params.get(key) ?? ''} commit={(value) => set(key, value)} />
  );
  const chips = (title: string, key: string, items: { value: string; label: string; mark?: ReactNode }[]) => (
    <fieldset><legend>{title}</legend>
      {items.map(({ value, label, mark }) => (
        <button key={value} type="button" className="net-chip" aria-pressed={params.getAll(key).includes(value)} onClick={() => toggle(key, value)}>{mark}{label}</button>
      ))}
    </fieldset>
  );
  const run = params.get('run') ?? '';
  const runs = network?.runs ?? [];
  return (
    <section className="panel net-filters" aria-label="Investigation filters">
      <div className="net-filter-grid">
        {text('wallet', 'wallet', 'Wallet or label', 'actor-01 or 0x…', 'inv-wallets')}
        <datalist id="inv-wallets">
          {network?.entities.filter(({ label }) => label).map(({ address, label }) => <option key={address} value={label!}>{address}</option>)}
        </datalist>
        {text('tx', 'tx', 'Transaction hash', '0x…')}
        {(['start', 'end'] as const).map((key) => (
          <label key={key}>{key === 'start' ? 'From (UTC)' : 'Before (UTC)'}
            <input type="datetime-local" value={params.get(key) ?? ''} onChange={(event) => set(key, event.target.value)} />
          </label>
        ))}
        {text('min', 'min', 'Min DUSD', '0')}
        {text('max', 'max', 'Max DUSD', 'No limit')}
        {text('minscore', 'score', 'Min score', '0')}
        {text('maxscore', 'score', 'Max score', '100')}
        <label>Audit status
          <select value={params.get('audit') ?? ''} onChange={(event) => set('audit', event.target.value)}>
            <option value="">Any status</option>
            {Object.entries(AUDIT).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </select>
        </label>
        <label>Revisions
          <select value={params.get('scope') ?? ''} onChange={(event) => set('scope', event.target.value)}>
            <option value="">Canonical</option><option value="historical">Historical</option><option value="all">Both</option>
          </select>
        </label>
        <label>Lab or dashboard run
          <select value={run} onChange={(event) => set('run', event.target.value)}>
            <option value="">Any run</option>
            {run && !runs.some(({ run_id }) => run_id === run) && <option value={run}>{run.slice(0, 8)}</option>}
            {runs.map(({ run_id, kind, created_at, events }) => <option key={run_id} value={run_id}>{run_id.slice(0, 8)} · {kind} · {events} · {formatUtc(created_at)}</option>)}
          </select>
        </label>
      </div>
      <div className="net-chips">
        {chips('Operation', 'operation', OPERATIONS.map((value) => ({ value, label: operationLabels[value] })))}
        {chips('Severity', 'severity', RISKS.filter((value) => !alerts || value === 'ELEVATED' || value === 'CRITICAL')
          .map((value) => ({ value, label: riskLabels[value], mark: <span className={`net-dot risk-${value}`} aria-hidden="true" /> })))}
        <button type="button" className="button" disabled={!active}
          onClick={() => { setCleared(cleared + 1); change((next) => FILTER_KEYS.forEach((key) => next.delete(key))); }}>
          <FilterX size={14} aria-hidden="true" /> Clear filters{active ? ` (${active})` : ''}
        </button>
      </div>
    </section>
  );
}

interface Column { title: string; sort?: Sort; cell: (record: EventRecord) => ReactNode }

function columns(view: string, data: Records, from: { from: string }): Column[] {
  const time = (value: string | null) => value ? <time dateTime={value}>{formatUtc(value)}</time> : '—';
  const operation = { title: 'Operation', sort: 'operation' as const, cell: (item: EventRecord) => operationLabels[item.operation as Operation] };
  const hash = { title: 'Transaction', cell: (item: EventRecord) => <><CopyHash value={item.tx_hash} label="transaction hash" />
    {!item.canonical && <span className="table-meta">Historical, revision {item.revision}</span>}</> };
  const score = { title: 'Risk score', sort: 'score' as const, cell: (item: EventRecord) =>
    item.risk_score === null ? <span className="text-dim">Awaiting</span> : <ScoreBar score={item.risk_score} severity={item.severity!} /> };
  const severity = { title: 'Severity', cell: (item: EventRecord) => <SeverityBadge severity={item.severity} /> };
  const audit = { title: 'Audit', cell: (item: EventRecord) => <AuditBadge status={item.audit_status} /> };
  const action = (section?: string) => ({ title: 'Action', cell: (item: EventRecord) => (
    <Link className="record-link" state={from} to={eventPath(item.event_id, item.revision, section)}
      aria-label={`Investigate transaction ${item.tx_hash}`}>Investigate</Link>) });
  return view === 'alerts' ? [
    { title: 'Detected (UTC)', sort: 'detected', cell: (item) => <>{time(item.raised_at)}{item.retracted_at && <span className="table-meta">Retracted</span>}</> },
    { title: 'Alert', cell: (item) => <CopyHash value={item.alert_id} label="alert identifier" /> },
    hash, operation, score, severity,
    { title: 'Model', cell: (item) => <span className="inv-model font-mono">{item.model_version}</span> },
    audit, action('audit'),
  ] : [
    { title: 'Block time (UTC)', sort: 'time', cell: (item) => time(item.block_timestamp) },
    hash, operation,
    { title: 'From', cell: (item) => <Party address={item.source} labels={data.labels} /> },
    { title: 'To', cell: (item) => <Party address={item.target} labels={data.labels} /> },
    { title: 'DUSD', sort: 'amount', cell: (item) => <span className="font-mono" title={`${item.amount_raw} raw units`}>{formatAmount(item.amount_raw, data.token_decimals)}</span> },
    score, severity, audit, action(),
  ];
}

function Table({ data, params, change }: { data: Records; params: URLSearchParams; change: Change }) {
  const view = viewOf(params);
  const { sort, direction } = sortOf(params);
  const shown = columns(view, data, here(useLocation()));
  const order = (key: Sort) => change((next) => {
    next.set('sort', key);
    next.set('dir', key === sort && direction === 'desc' ? 'asc' : 'desc');
  });
  return (
    <>
      <div className="inv-sort">
        <label>Sort by <select value={sort} onChange={(event) => change((next) => { next.set('sort', event.target.value); })}>
          {shown.flatMap((column) => column.sort ? [<option key={column.sort} value={column.sort}>{SORTS[column.sort]}</option>] : [])}
        </select></label>
        <button type="button" className="button" onClick={() => order(sort)}>{direction === 'desc' ? 'Descending' : 'Ascending'}</button>
      </div>
      <div className="table-scroll" tabIndex={0} role="region" aria-label={view === 'alerts' ? 'Risk alerts' : 'All transactions'}>
        <table className="data-table inv-table">
          <thead><tr>{shown.map(({ title, sort: key }) => (
            <th key={title} scope="col" aria-sort={key === sort ? direction === 'desc' ? 'descending' : 'ascending' : undefined}>
              {key ? <button type="button" onClick={() => order(key)}>{title}
                {key !== sort ? <ArrowUpDown size={11} aria-hidden="true" /> : direction === 'desc' ? <ArrowDown size={11} aria-hidden="true" /> : <ArrowUp size={11} aria-hidden="true" />}
              </button> : title}
            </th>
          ))}</tr></thead>
          <tbody>{data.items.map((item) => (
            <tr key={`${item.event_id}:${item.revision}`} data-event={item.event_id}>
              {shown.map(({ title, cell }) => <td key={title} data-label={title}><div>{cell(item)}</div></td>)}
            </tr>
          ))}</tbody>
        </table>
      </div>
    </>
  );
}

export function RecordsWorkspace() {
  const [params, setParams] = useSearchParams();
  const view = viewOf(params);
  const query = toQuery(params);
  const read = useMemo(() => (signal: AbortSignal) => investigationApi.records(query, signal), [query]);
  const { data, error, loading } = useRetained(read, 10_000);
  const metrics = useLabResource(monitoringApi.metrics, 10_000);
  const change: Change = (update, keepPage = false) => {
    // The router's updater sees the last rendered URL, so quick changes would undo each other.
    const next = new URLSearchParams(window.location.search);
    update(next);
    if (!keepPage) next.delete('page');
    setParams(next, { replace: !keepPage });
  };
  const page = pageOf(params);
  const pages = Math.max(1, Math.ceil((data?.total ?? 0) / PAGE_SIZE));
  const totals = metrics.data;
  const scored = totals && Object.values(totals.severities).reduce((sum, value) => sum + (value ?? 0), 0);
  const counters: [string, string][] = [
    ['Canonical transactions', formatCount(totals?.transactions)],
    ['Normal', formatCount(totals && (totals.severities.NORMAL ?? 0))],
    ['Elevated', formatCount(totals && (totals.severities.ELEVATED ?? 0))],
    ['Critical', formatCount(totals && (totals.severities.CRITICAL ?? 0))],
    ['Awaiting prediction', formatCount(totals && Math.max(0, totals.transactions - scored!))],
    ['Critical alerts with confirmed proof', totals ? `${formatCount(totals.confirmed_proofs)} of ${formatCount(totals.severities.CRITICAL ?? 0)}` : '—'],
  ];
  return (
    <div className="net inv">
      <div className="page-intro">
        <div><h1>Investigation Center</h1><p>Examine recorded transactions, model inputs, alerts and proofs.</p></div>
        <Badge tone={error || metrics.error ? 'elevated' : data ? 'normal' : 'muted'}>{error || metrics.error ? data ? 'Stale' : 'Unavailable' : data ? 'Live' : 'Connecting'}</Badge>
      </div>
      <dl className="panel net-stats inv-summary" aria-label="Recorded totals">
        {counters.map(([label, value]) => <div key={label} data-stat={label}><dt>{label}</dt><dd>{value}</dd></div>)}
      </dl>
      <div className="inv-views">
        <div className="net-modes" role="group" aria-label="Investigation view">
          {(['transactions', 'alerts'] as const).map((value) => (
            <button key={value} type="button" aria-pressed={view === value} onClick={() => change((next) => {
              for (const key of ['view', 'sort', 'dir']) next.delete(key);
              if (value === 'alerts') next.set('view', 'alerts');
            })}>{value === 'alerts' ? 'Risk alerts' : 'All transactions'}</button>
          ))}
        </div>
        {view === 'alerts' && <p>Alerts are experimental anomaly scores of 95 or more. They are not confirmed fraud.</p>}
      </div>
      <Filters params={params} change={change} />
      <section className="panel inv-results" aria-label="Results" aria-busy={loading}>
        {error && <p className="resource-error" role="alert">{error}{data && ' The table shows the last data received.'}</p>}
        {!data ? !error && <LoadingState label="Loading records" lines={5} /> : (
          <>
            <p className="inv-count" role="status">{loading ? 'Loading' : `${formatCount(data.total)} matching ${view === 'alerts' ? 'alerts' : 'transactions'}`}</p>
            {data.items.length ? <Table data={data} params={params} change={change} />
              : <EmptyState>{data.total ? 'This page is past the last result.' : FILTER_KEYS.some((key) => params.has(key)) ? 'No records match these filters.' : 'No records have been collected yet.'}</EmptyState>}
            <nav className="inv-pages" aria-label="Result pages">
              <button type="button" className="button" disabled={page <= 1} onClick={() => change((next) => { next.set('page', String(Math.min(page - 1, pages))); }, true)}>Previous</button>
              <span>Page {page} of {pages}</span>
              <button type="button" className="button" disabled={page >= pages} onClick={() => change((next) => { next.set('page', String(page + 1)); }, true)}>Next</button>
            </nav>
          </>
        )}
      </section>
    </div>
  );
}
