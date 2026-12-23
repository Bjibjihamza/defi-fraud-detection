import { FilterX } from 'lucide-react';
import { useMemo, useState } from 'react';
import { Link, useLocation } from 'react-router-dom';
import { CopyHash, EmptyState, LoadingState, SeverityBadge } from '../../components/Monitor';
import { here, proofPath } from '../../lib/navigation';
import { BackLink } from '../../components/BackLink';
import { Pager, SortableTable, useUrlFilters } from '../../components/SortableTable';
import type { Column } from '../../components/SortableTable';
import { formatCount, formatUtc, operationLabels } from '../../lib/format';
import { useRetained } from '../investigation/api';
import { PAGE_SIZE, pageOf } from '../investigation/model';
import { ScoreBar } from '../investigation/parts';
import { OPERATIONS } from '../network/model';
import { TextFilter } from '../network/NetworkFilters';
import { auditApi } from './api';
import type { AnchorState, ProofRecord } from './api';
import { ANCHOR_STATES, StateBadge } from './parts';
import { FILTERS, SORTS, sortOf, toQuery } from './query';
import type { Sort } from './query';

export function Proofs() {
  const [params, change] = useUrlFilters();
  const [cleared, setCleared] = useState(0);
  const from = here(useLocation());
  const query = toQuery(params);
  const read = useMemo(() => (signal: AbortSignal) => auditApi.proofs(query, signal), [query]);
  const { data, error, loading } = useRetained(read, 10_000);
  const active = FILTERS.filter((key) => params.has(key)).length;
  const set = (key: string, value: string) => change((next) => { if (value) next.set(key, value); else next.delete(key); });
  const toggle = (value: string) => change((next) => {
    const values = next.getAll('operation');
    next.delete('operation');
    (values.includes(value) ? values.filter((item) => item !== value) : [...values, value]).forEach((item) => next.append('operation', item));
  });
  const columns: Column<ProofRecord, Sort>[] = [
    { title: 'Confirmed (UTC)', sort: 'confirmed', cell: (item) => item.confirmed_at ? <time dateTime={item.confirmed_at}>{formatUtc(item.confirmed_at)}</time> : '—' },
    { title: 'Alert', cell: (item) => <><CopyHash value={item.alert_id} label="alert identifier" />
      <span className="table-meta"><Link className="record-link" state={from} to={proofPath(item.alert_id)} aria-label={`Open proof ${item.alert_id}`}>Open proof</Link></span></> },
    { title: 'DeFi transaction', cell: (item) => <><CopyHash value={item.original_tx_hash} label="original transaction hash" />
      <span className="table-meta">{item.canonical ? 'Canonical' : 'Historical'}, revision {item.revision}</span></> },
    { title: 'Operation', sort: 'operation', cell: (item) => operationLabels[item.operation] },
    { title: 'Risk score', sort: 'score', cell: (item) => <><ScoreBar score={item.risk_score} severity={item.severity} /><span className="table-meta"><SeverityBadge severity={item.severity} /></span></> },
    { title: 'Evidence digest', cell: (item) => <CopyHash value={item.digest} label="evidence digest" /> },
    { title: 'Anchor transaction', cell: (item) => <CopyHash value={item.anchor_tx_hash} label="anchor transaction hash" /> },
    { title: 'Block', sort: 'block', cell: (item) => formatCount(item.anchor_block) },
    { title: 'Gas', sort: 'gas', cell: (item) => formatCount(item.gas_used) },
    { title: 'Anchor status', cell: (item) => <StateBadge state={item.state} /> },
  ];
  const text = (key: string, label: string) => (
    <TextFilter key={`${key}-${cleared}`} name="tx" label={label} placeholder="0x…" value={params.get(key) ?? ''} commit={(value) => set(key, value)} />
  );
  return (
    <>
      <BackLink />
      <section className="panel net-filters" aria-label="Proof filters">
        <div className="net-filter-grid">
          {text('alert', 'Alert ID')}{text('tx', 'DeFi transaction hash')}{text('anchor', 'Anchor transaction hash')}{text('digest', 'Evidence digest')}
          {(['start', 'end'] as const).map((key) => (
            <label key={key}>{key === 'start' ? 'Confirmed from (UTC)' : 'Confirmed before (UTC)'}
              <input type="datetime-local" value={params.get(key) ?? ''} onChange={(event) => set(key, event.target.value)} />
            </label>
          ))}
          <label>Anchor status
            <select value={params.get('state') ?? ''} onChange={(event) => set('state', event.target.value)}>
              <option value="">Any status</option>
              {(Object.keys(ANCHOR_STATES) as AnchorState[]).map((state) => <option key={state} value={state}>{ANCHOR_STATES[state][0]}</option>)}
            </select>
          </label>
          <label>Event revisions
            <select value={params.get('scope') ?? ''} onChange={(event) => set('scope', event.target.value)}>
              <option value="">All revisions</option><option value="canonical">Canonical</option><option value="historical">Historical</option>
            </select>
          </label>
        </div>
        <div className="net-chips">
          <fieldset><legend>Operation</legend>{OPERATIONS.map((value) => (
            <button key={value} type="button" className="net-chip" aria-pressed={params.getAll('operation').includes(value)} onClick={() => toggle(value)}>{operationLabels[value]}</button>
          ))}</fieldset>
          <button type="button" className="button" disabled={!active}
            onClick={() => { setCleared(cleared + 1); change((next) => FILTERS.forEach((key) => next.delete(key))); }}>
            <FilterX size={14} aria-hidden="true" /> Clear filters{active ? ` (${active})` : ''}</button>
        </div>
      </section>
      <section className="panel inv-results" aria-label="Results" aria-busy={loading}>
        {error && <p className="resource-error" role="alert">{error}{data && ' The table shows the last data received.'}</p>}
        {!data ? !error && <LoadingState label="Loading proofs" lines={5} /> : (
          <>
            <p className="inv-count" role="status">{loading ? 'Loading' : `${formatCount(data.total)} matching proofs`}</p>
            {data.items.length ? <SortableTable label="Audit proofs" items={data.items} columns={columns} names={SORTS} {...sortOf(params)}
              change={change} rowKey={(item) => item.alert_id} rowId={(item) => item.alert_id} />
              : <EmptyState>{data.total ? 'This page is past the last result.' : active ? 'No proofs match these filters.' : 'No audit proofs have been recorded yet.'}</EmptyState>}
            <Pager page={pageOf(params)} pages={Math.max(1, Math.ceil(data.total / PAGE_SIZE))} change={change} />
          </>
        )}
      </section>
    </>
  );
}
