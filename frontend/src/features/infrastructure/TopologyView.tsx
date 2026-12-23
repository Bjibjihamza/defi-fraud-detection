import { Maximize2, Minimize2, Minus, Plus, RotateCcw, Scan } from 'lucide-react';
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { EmptyState } from '../../components/Monitor';
import { formatClock } from '../../lib/format';
import { Segments } from '../ml/parts';
import type { EdgeKind, ObservedState } from './api';
import { createGraph, shapes } from './graph';
import { Inspector } from './Inspector';
import { edgeLabels, shownState, stateLabels, trace } from './model';
import type { Change, Trace } from './model';
import { Go, StateBadge, eventPath } from './parts';
import type { View } from './parts';

const traces: Record<Trace, string> = { direct: 'Direct', upstream: 'Upstream', downstream: 'Downstream' };
const states: ObservedState[] = ['HEALTHY', 'DEGRADED', 'UNAVAILABLE', 'UNKNOWN', 'STALE'];

function Legend() {
  return (
    <details className="net-legend infra-legend" open>
      <summary>Legend</summary>
      <ul>
        <li><i className="infra-key is-service" aria-hidden="true" /> Docker container</li>
        <li><i className="infra-key is-logical" aria-hidden="true" /> Topic, contract or folder</li>
        {states.map((state) => <li key={state}><svg className="infra-glyph" viewBox="-8 -8 16 16" data-state={state} aria-hidden="true"><path className="infra-state-shape" d={shapes[state]} /></svg> {stateLabels[state]}</li>)}
      </ul>
      <ul>{(Object.entries(edgeLabels) as [EdgeKind, string][]).map(([kind, label]) => (
        <li key={kind}><svg className={`infra-sample infra-edge kind-${kind}`} viewBox="0 0 34 8" aria-hidden="true"><path className="infra-line" d="M1,4H33" /></svg> {label}</li>
      ))}</ul>
      <p>Lines are connections that the code uses, and arrows follow the data. They do not show traffic. A part lights up briefly only when a stored record of its stage or a new block appears between two checks. Drag to move, pinch or hold Ctrl while scrolling to zoom.</p>
    </details>
  );
}

function Activity({ changes, watching }: { changes: Change[]; watching: boolean }) {
  return (
    <section className="panel infra-activity" aria-labelledby="infra-activity">
      <h2 id="infra-activity">Observed activity</h2>
      {changes.length === 0 ? <p className="net-note">{watching ? 'No new records or blocks since you opened this page.' : 'Updates are not running.'}</p> : (
        <ol aria-live="polite">{changes.map((change) => (
          <li key={change.id}><time>{formatClock(change.seen)}</time><span>{change.text}</span>{change.event && <Go className="net-link" to={eventPath(change.event)}>Latest event</Go>}</li>
        ))}</ol>
      )}
    </section>
  );
}

export function TopologyView({ view, changes, latest, paused }: { view: View; changes: Change[]; latest: Change[]; paused: boolean }) {
  const { topology, status, stale } = view;
  const [params, setParams] = useSearchParams();
  const [expanded, setExpanded] = useState(false);
  const selected = params.get('focus') ?? '';
  const mode: Trace = params.get('trace') === 'upstream' || params.get('trace') === 'downstream' ? params.get('trace') as Trace : 'direct';
  const svg = useRef<SVGSVGElement>(null);
  const graph = useRef<ReturnType<typeof createGraph> | null>(null);
  const change = useCallback((key: string, value: string) => {
    // The router's updater sees the last rendered URL, so quick changes would undo each other.
    const next = new URLSearchParams(window.location.search);
    if (value) next.set(key, value); else next.delete(key);
    setParams(next, { replace: true });
  }, [setParams]);
  const select = useCallback((id: string) => change('focus', id), [change]);
  const choose = useRef(select);
  choose.current = select;

  const services = useMemo(() => topology.nodes.filter(({ service }) => service), [topology]);
  const observed = useMemo(() => Object.fromEntries(services.map(({ id }) => [id, shownState(status, id, stale)])), [services, status, stale]);
  const known = topology.nodes.some(({ id }) => id === selected) || topology.edges.some(({ id }) => id === selected);
  const related = useMemo(() => trace(selected, mode, topology.nodes, topology.edges), [selected, mode, topology]);

  useLayoutEffect(() => {
    const created = createGraph(svg.current!, (id) => choose.current(id));
    graph.current = created;
    return () => { created.destroy(); graph.current = null; };
  }, []);
  useEffect(() => { graph.current?.topology(topology.nodes, topology.edges); }, [topology]);
  useEffect(() => { graph.current?.states(observed); }, [observed]);
  useEffect(() => { graph.current?.highlight(selected, related); }, [topology, selected, related]);
  const shown = useRef(latest); // Changes seen before this view opened are not replayed.
  useEffect(() => {
    if (latest === shown.current) return;
    shown.current = latest;
    graph.current?.pulse(latest.flatMap(({ parts }) => parts));
  }, [latest]);
  useEffect(() => {
    if (!expanded) return;
    const close = (event: KeyboardEvent) => { if (event.key === 'Escape') setExpanded(false); };
    window.addEventListener('keydown', close);
    return () => window.removeEventListener('keydown', close);
  }, [expanded]);

  const totals = states.map((state) => [state, Object.values(observed).filter((value) => value === state).length] as const).filter(([, total]) => total);
  const controls = [
    { label: 'Zoom in', icon: Plus, run: () => graph.current?.zoomBy(1.35) }, { label: 'Zoom out', icon: Minus, run: () => graph.current?.zoomBy(1 / 1.35) },
    { label: 'Fit to view', icon: Scan, run: () => graph.current?.fit() }, { label: 'Reset layout', icon: RotateCcw, run: () => graph.current?.reset() },
    { label: expanded ? 'Exit expanded view' : 'Expand graph', icon: expanded ? Minimize2 : Maximize2, run: () => setExpanded(!expanded) },
  ];
  const node = topology.nodes.find(({ id }) => id === selected);
  const alone = node && mode !== 'direct' && ![...related].some((id) => topology.edges.some((edge) => edge.id === id));
  return (
    <div className="infra-workspace">
      <section className={`panel infra-stage ${expanded ? 'is-expanded' : ''}`} aria-label="Infrastructure topology">
        <div className="net-bar">
          <p className="infra-summary" role="status"><strong>{services.length} services</strong>{totals.map(([state, total]) => <span key={state} data-total={state}>{total} {stateLabels[state].toLowerCase()}</span>)}</p>
          <div className="infra-bar-end">
            <Segments label="Highlighted connections" options={traces} value={mode} onChange={(value) => change('trace', value === 'direct' ? '' : value)} />
            <div className="infra-controls" role="toolbar" aria-label="Graph view">{controls.map(({ label, icon: Icon, run }) => (
              <button key={label} type="button" className="icon-button" aria-label={label} title={label} onClick={run}><Icon size={16} aria-hidden="true" /></button>
            ))}</div>
          </div>
        </div>
        <div className="infra-canvas"><svg ref={svg} role="group" aria-label="Infrastructure graph" /></div>
        {known && (
          <p className="infra-selection" role="status">
            {node ? <><strong>{node.label}</strong>{node.service && <StateBadge state={observed[node.id]} />}<span>{node.service ? status?.services[node.id]?.reason ?? 'Not observed yet.' : node.role}</span></>
              : <><strong>{edgeLabels[topology.edges.find(({ id }) => id === selected)!.kind]}</strong><span>{topology.edges.find(({ id }) => id === selected)!.detail}</span></>}
            {alone && <span>Nothing {mode} of it: it only exchanges requests in both directions, or the flow ends here.</span>}
            {!expanded && <a className="net-link" href="#infra-details" onClick={(event) => { event.preventDefault(); document.getElementById('infra-details')?.scrollIntoView({ block: 'start' }); }}>Show details</a>}
          </p>
        )}
        <Legend />
      </section>
      <div id="infra-details" className="infra-details">
        {selected && !known ? <div className="panel inv-waiting"><EmptyState>This component is not part of the deployment.</EmptyState></div> : <Inspector selected={selected} view={view} onSelect={select} />}
        <Activity changes={changes} watching={!paused} />
      </div>
    </div>
  );
}
