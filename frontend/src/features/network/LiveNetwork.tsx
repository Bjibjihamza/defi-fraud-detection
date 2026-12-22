import { AlertCircle, Pause, Play, RefreshCw } from 'lucide-react';
import { useCallback, useEffect, useMemo, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { Badge, CopyHash, EmptyState, LoadingState, SeverityBadge } from '../../components/Monitor';
import { formatAmount, formatClock, formatCount, formatScore, formatUtc, operationLabels } from '../../lib/format';
import { LOADED_EVENTS, toQuery } from './filters';
import { MAX_DRAWN_EVENTS, OPERATIONS, RISKS, aggregate, buildGraph, countRisks, nameOf, relationId, sum } from './model';
import type { Changes, Mode } from './model';
import { NetworkFilters, riskLabels } from './NetworkFilters';
import { NetworkGraph } from './NetworkGraph';
import { EventPanel, MissingEvent, NetworkSummary, RelationPanel, WalletPanel } from './NetworkPanels';
import { REFRESH_SECONDS, useNetwork } from './useNetwork';
import './network.css';

const NONE: string[] = [];
const PAGE = 50;

function describe({ added, replaced, scored, proofs, left }: Changes) {
  return ([[added.length, 'new'], [scored, 'newly scored'], [proofs, 'proof updates'], [replaced, 'replaced'], [left, 'no longer in view']] as const)
    .filter(([count]) => count).map(([count, label]) => `${count} ${label}`).join(' · ');
}

function Legend() {
  return (
    <details className="net-legend">
      <summary>Legend and scales</summary>
      <ul>
        <li><span className="net-key-wallet" aria-hidden="true" /> Wallet</li>
        <li><span className="net-key-contract" aria-hidden="true" /> Smart contract</li>
        {OPERATIONS.map((operation) => (
          <li key={operation}><svg className={`net-sample op-${operation}`} viewBox="0 0 26 8" aria-hidden="true"><path d="M1,4H25" /></svg> {operationLabels[operation]}</li>
        ))}
        {RISKS.map((risk) => <li key={risk}><span className={`net-dot risk-${risk}`} aria-hidden="true" /> {riskLabels[risk]}</li>)}
      </ul>
      <p>Arrows show the direction of the money. Line style shows the operation and colour shows the model severity. Thickness follows the square root of the DUSD amount, or of the total when aggregated, between fixed limits relative to the largest visible value. Node size follows the number of matching operations in the same way.</p>
      <p>An aggregated edge takes the highest severity it contains. Critical is a model prediction, not confirmed fraud.</p>
    </details>
  );
}

export function LiveNetwork() {
  const [params, setParams] = useSearchParams();
  const [paused, setPaused] = useState(false);
  const [expanded, setExpanded] = useState(false);
  const [focus, setFocus] = useState(true);
  const [rows, setRows] = useState(PAGE);
  const query = toQuery(params);
  const { snapshot, error, updatedAt, changes, fetching, outdated, refresh } = useNetwork(query, paused);
  const mode: Mode = params.get('mode') === 'individual' ? 'individual' : 'aggregated';
  const selected = params.get('focus') ?? '';

  const change = useCallback((update: (next: URLSearchParams) => void) => {
    // The router's updater sees the last rendered URL, so quick changes would undo each other.
    const next = new URLSearchParams(window.location.search);
    update(next);
    setParams(next, { replace: true });
  }, [setParams]);
  const select = useCallback((id: string) => change((next) => { if (id) next.set('focus', id); else next.delete('focus'); }), [change]);

  useEffect(() => {
    if (!expanded) return;
    const close = (event: KeyboardEvent) => { if (event.key === 'Escape') setExpanded(false); };
    window.addEventListener('keydown', close);
    return () => window.removeEventListener('keydown', close);
  }, [expanded]);

  const events = snapshot?.events;
  const graph = useMemo(() => snapshot
    ? buildGraph(snapshot.events, snapshot.entities, mode, snapshot.token_decimals) : { nodes: [], links: [] },
  [snapshot, mode]);
  const relations = useMemo(() => aggregate(events ?? []), [events]);
  const event = events?.find(({ event_id }) => event_id === selected);
  const relation = relations.find(({ id }) => id === selected);
  const isAddress = /^0x[0-9a-f]{40}$/.test(selected);
  const related = useMemo(() => new Set(graph.links.filter((link) =>
    link.id === selected || link.source === selected || link.target === selected
    || (event && (link.events.includes(selected) || link.id === relationId(event)))
    || (relation && relationId({ ...relation.events[0], ...link }) === relation.id)).map(({ id }) => id)),
  [graph, selected, event, relation]);

  const risks = countRisks(events ?? []);
  const hidden = mode === 'individual' ? Math.max(0, (events?.length ?? 0) - MAX_DRAWN_EVENTS) : 0;
  const count = (type: string) => graph.nodes.filter((node) => node.type === type).length;
  const status = error ? ['Stale', 'elevated'] as const : paused ? ['Paused', 'muted'] as const
    : snapshot ? ['Live', 'normal'] as const : ['Connecting', 'muted'] as const;

  return (
    <div className="net">
      <div className="page-intro">
        <div><h1>Live Transaction Network</h1><p>Follow real DUSD movements between wallets and the lending protocol.</p></div>
        <div className="overview-controls">
          <Badge tone={snapshot || !error ? status[1] : 'critical'}>{snapshot || !error ? status[0] : 'Unavailable'}</Badge>
          <span className="refresh-clock" data-updated={updatedAt}>{updatedAt ? `Updated ${formatClock(updatedAt)} UTC` : 'No data yet'}</span>
          <button type="button" className="button" aria-pressed={paused} title={`Refreshes every ${REFRESH_SECONDS} seconds`} onClick={() => setPaused(!paused)}>
            {paused ? <Play size={14} aria-hidden="true" /> : <Pause size={14} aria-hidden="true" />}{paused ? 'Resume' : 'Pause'}
          </button>
          <button type="button" className="button" disabled={fetching} onClick={refresh}><RefreshCw size={14} aria-hidden="true" /> Refresh</button>
        </div>
      </div>
      {error && <p className="overview-error" role="alert"><AlertCircle size={16} aria-hidden="true" />{error}{snapshot && ' The graph shows the last data received.'}</p>}
      <NetworkFilters params={params} change={change} snapshot={snapshot} />

      {!snapshot ? (!error && <div className="panel net-loading"><LoadingState label="Loading transaction network" lines={5} /></div>) : (
        <div className={`net-workspace ${expanded ? 'is-expanded' : ''}`}>
          <section className="panel net-stage" aria-label="Transaction network" aria-busy={outdated}>
            <div className="net-bar">
              <div className="net-modes" role="group" aria-label="Graph mode">
                {(['aggregated', 'individual'] as const).map((value) => (
                  <button key={value} type="button" aria-pressed={mode === value}
                    onClick={() => change((next) => { if (value === 'aggregated') next.delete('mode'); else next.set('mode', value); })}>
                    {value === 'individual' ? 'Individual transactions' : 'Aggregated relationships'}
                  </button>
                ))}
              </div>
              <label className="net-focus"><input type="checkbox" checked={focus} onChange={(item) => setFocus(item.target.checked)} /> Highlight neighbours</label>
            </div>
            <dl className="net-stats" aria-label="Statistics for the current filters">
              {([
                ['Operations', `${formatCount(snapshot.events.length)} of ${formatCount(snapshot.total_events)}`],
                ['Wallets', count('wallet')], ['Contracts', count('contract')],
                ['Volume', `${formatAmount(String(sum(snapshot.events)), snapshot.token_decimals)} DUSD`],
                ['Elevated', risks.ELEVATED], ['Critical', risks.CRITICAL], ['Awaiting score', risks.PENDING],
              ] as const).map(([label, value]) => <div key={label} data-stat={label}><dt>{label}</dt><dd>{value}</dd></div>)}
            </dl>
            <p className={`net-coverage ${snapshot.truncated || hidden ? 'is-partial' : ''}`} role="status">
              {snapshot.truncated
                ? `Partial result: only the newest ${formatCount(snapshot.events.length)} of ${formatCount(snapshot.matched_events)} matching operations are loaded. Totals, relationships and the list exclude ${formatCount(snapshot.matched_events - snapshot.events.length)} older ones. Narrow the filters to include them.`
                : `Complete: all ${formatCount(snapshot.matched_events)} matching operations are loaded (limit ${LOADED_EVENTS}).`}
              {mode === 'individual' && (hidden
                ? ` The graph draws the newest ${MAX_DRAWN_EVENTS} and hides ${formatCount(hidden)}. Totals and the list still count them.`
                : ` The graph draws up to ${MAX_DRAWN_EVENTS} individual transactions.`)}
            </p>
            <div className="net-graph-area">
              <NetworkGraph {...graph} selected={selected} related={related} focus={focus}
                added={changes?.added ?? NONE} stamp={changes?.at ?? 0} expanded={expanded}
                onExpand={() => setExpanded(!expanded)} onSelect={select} />
              {!snapshot.events.length && <div className="net-empty"><EmptyState>{snapshot.total_events === 0
                ? 'No canonical transactions have been collected yet.' : 'No events match these filters.'}</EmptyState></div>}
            </div>
            <p className="net-activity" role="status">
              {outdated ? 'Applying filters' : changes ? `Latest change ${formatClock(changes.at)} UTC: ${describe(changes)}` : 'No changes since this view loaded.'}
            </p>
            <Legend />
          </section>

          <aside className="panel net-panel" aria-label="Investigation panel">
            {event ? <EventPanel event={event} snapshot={snapshot} select={select} />
              : relation ? <RelationPanel relation={relation} snapshot={snapshot} select={select} />
                : isAddress ? <WalletPanel key={selected} address={selected} snapshot={snapshot} select={select} />
                  : /^\d+:0x[0-9a-f]{64}:\d+$/.test(selected) ? <MissingEvent key={selected} id={selected} snapshot={snapshot} select={select} />
                    : <NetworkSummary snapshot={snapshot} select={select} />}
          </aside>
        </div>
      )}

      {snapshot && snapshot.events.length > 0 && (
        <details className="panel net-list">
          <summary>Transaction list <span>{formatCount(snapshot.events.length)} matching</span></summary>
          <div className="table-scroll" tabIndex={0} role="region" aria-label="Matching transactions">
            <table className="data-table">
              <thead><tr>{['Operation', 'From', 'To', 'DUSD', 'Score', 'Severity', 'Proof', 'Block time (UTC)', 'Transaction'].map((name) => <th key={name} scope="col">{name}</th>)}</tr></thead>
              <tbody>{snapshot.events.slice(0, rows).map((item) => (
                <tr key={item.event_id} data-event={item.event_id} className={item.event_id === selected ? 'is-selected' : ''}>
                  <td><button type="button" className="net-link" onClick={() => select(item.event_id)}>{operationLabels[item.operation]}</button></td>
                  <td>{nameOf(item.source, snapshot.entities)}</td><td>{nameOf(item.target, snapshot.entities)}</td>
                  <td className="font-mono">{formatAmount(item.amount_raw, snapshot.token_decimals)}</td>
                  <td>{item.risk_score === null ? '—' : formatScore(item.risk_score)}</td>
                  <td><SeverityBadge severity={item.severity} /></td>
                  <td>{item.proof_status?.toLowerCase() ?? '—'}</td>
                  <td>{formatUtc(item.block_timestamp)}</td>
                  <td><CopyHash value={item.tx_hash} label="listed transaction hash" /></td>
                </tr>
              ))}</tbody>
            </table>
          </div>
          {snapshot.events.length > rows && <button type="button" className="button" onClick={() => setRows(rows + PAGE)}>Show {PAGE} more</button>}
        </details>
      )}
    </div>
  );
}
