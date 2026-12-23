import { X } from 'lucide-react';
import type { ReactNode } from 'react';
import { CopyHash } from '../../components/Monitor';
import { formatCount } from '../../lib/format';
import { useLabResource } from '../lab/useLab';
import { STATIC, mlApi } from '../ml/api';
import { useReport } from '../ml/parts';
import { infrastructureApi } from './api';
import type { Kafka, SourceId, TopologyEdge, TopologyNode } from './api';
import { edgeLabels, formatMs, groupLabels, kindLabels, shownState } from './model';
import { Facts, Go, StateBadge, Time } from './parts';
import type { View } from './parts';

type Fact = [string, ReactNode];
const count = (value: number | null | undefined) => value === null || value === undefined ? null : formatCount(value);
const sources: Record<string, SourceId> = { postgres: 'postgres', kafka: 'kafka', anvil: 'anvil', sentinel: 'sentinel', dashboard: 'dashboard' };

function Block({ title, note, facts, children }: { title: string; note?: string; facts?: Fact[]; children?: ReactNode }) {
  return <section className="infra-block"><h3>{title}</h3>{facts && <Facts items={facts} />}{children}{note && <p className="net-note">{note}</p>}</section>;
}

function offsets(kafka: Kafka | null | undefined, stream: string) {
  const topic = kafka?.topics.find((item) => item.stream === stream);
  const groups = kafka?.groups.flatMap((group) => group.partitions.filter((part) => part.topic === topic?.name).map((part) => ({ ...part, group }))) ?? [];
  return { topic, groups };
}

function Report({ missing }: { missing: number | null }) {
  const { data, error } = useReport(mlApi.coverage, STATIC);
  return <Facts items={[
    ['Awaiting prediction', count(missing)],
    ['Evaluation report', data ? <>Built <Time value={data.generated_at} /></> : error ? `Unavailable. ${error}.` : 'Loading'],
    ['Explanations', data ? `${formatCount(data.explained)} of ${formatCount(data.predictions)} predictions` : null],
  ]} />;
}

// The recorded durations in which one component does the work.
const durations: Record<string, string[]> = {
  collector: ['receipt_collected', 'relay:transactions.onchain'], 'session-producer': ['relay:transactions.offchain'], enricher: ['enrichment', 'relay:transactions.enriched'],
  'ml-worker': ['inference', 'scoring'], 'audit-worker': ['alert_proof', 'anchor_receipt'], 'simulation-runner': ['submit_receipt'],
};

function Durations({ id }: { id: string }) {
  const { data, error } = useLabResource(infrastructureApi.performance, 60_000);
  const items = durations[id].map((name): Fact => {
    const timing = data?.timings.find((item) => item.id === name);
    const title = name.startsWith('relay:') ? 'Outbox to Kafka' : timing?.title ?? name.replace('_', ' ');
    return [title, timing ? timing.count ? `Median ${formatMs(timing.median_ms)}, P95 ${formatMs(timing.p95_ms)}, ${count(timing.count)} samples` : 'No samples' : error ? null : 'Loading'];
  });
  if (id === 'audit-worker') items.push(['Gas per anchor', data ? `Median ${count(data.gas_used.median) ?? '—'}, ${count(data.total_gas)} in total` : error ? null : 'Loading']);
  return <Block title="Recorded durations" facts={items} note="Over the whole recorded history, not the current speed." ><Go to="/infrastructure/performance">Open all durations</Go></Block>;
}

/** Facts that exist only for one component. Counts come from stored records, not from a process. */
function Specific({ node, view: { status, topology } }: { node: TopologyNode; view: View }) {
  const { chain, kafka, database } = status ?? {};
  const stage = (id: string) => status?.stages?.find((item) => item.id === id);
  const outbox = (topic: string) => database?.outbox.find((item) => item.topic.endsWith(topic));
  const group = kafka?.groups.find((item) => item.service === node.id);
  const consumer: Fact[] = [
    ['Consumer group', group?.group_id], ['Group state', group?.state && `${group.state[0]}${group.state.slice(1).toLowerCase()}, ${count(group.members) ?? 'unknown'} member${group.members === 1 ? '' : 's'}`],
    ['Consumer lag', group?.lag === null || group === undefined ? null : `${count(group.lag)} offsets`],
  ];
  const sending = (topic: string): Fact[] => {
    const row = outbox(topic);
    return [['Outbox', database ? `${count(row?.pending ?? 0)} waiting of ${count(row?.stored ?? 0)} stored` : null], ['Last published', <Time value={database ? row?.last_sent_at ?? null : undefined} />]];
  };
  const behind = chain && database?.checkpoint && topology.collector_confirmations !== null
    ? Math.max(0, chain.latest_block - topology.collector_confirmations - database.checkpoint.scanned_block) : null;
  const contracts = topology.contracts && Object.entries(topology.contracts);

  switch (node.id) {
    case 'anvil': return <>
      <Block title="Chain" facts={[
        ['Chain ID', chain?.chain_id ?? topology.chain_id], ['Latest block', count(chain?.latest_block)], ['Block hash', chain && <CopyHash value={chain.latest_block_hash} label="block hash" />],
        ['Client', chain?.client_version], ['Collector', database?.checkpoint && `Scanned to block ${count(database.checkpoint.scanned_block)}`],
        ['Behind', behind === null ? null : `${count(behind)} blocks`],
        ['Confirmations', topology.collector_confirmations === null ? null : `${topology.collector_confirmations} for events, ${topology.audit_confirmations ?? 'unknown'} for anchors`],
      ]} note="Block timestamps are set by the simulator and are not used for timings." />
      <Block title="Deployed contracts" facts={contracts?.map(([name, item]) => [name, <CopyHash value={item.address} label={`${name} address`} />]) ?? [['Contracts', null]]} />
    </>;
    case 'DeFiPlatform': case 'AuditRegistry': return <Block title="Contract" facts={[
      ['Address', topology.contracts ? <CopyHash value={topology.contracts[node.id].address} label={`${node.id} address`} /> : null], ['Deployed at', topology.contracts && `Block ${topology.contracts[node.id].block_number}`],
      ['On the chain', chain ? chain.deployment_verified ? 'Confirmed by RPC' : 'Not confirmed' : null],
      node.id === 'DeFiPlatform' ? ['Events collected', count(stage('collection')?.count)] : ['Confirmed anchors', count(stage('anchoring')?.count)],
    ]} />;
    case 'kafka': return <Block title="Broker" facts={[
      ['Brokers', count(kafka?.brokers)], ['Pipeline topics', kafka && kafka.topics.filter(({ stream }) => stream).length],
      ['Consumer groups', kafka && kafka.groups.map((item) => `${item.group_id}: ${item.lag === null ? 'lag unavailable' : `lag ${item.lag}`}`).join(', ')],
      ['Internal topics', kafka && (kafka.internal_topics.join(', ') || 'None')], ['Version', 'Configured image only. The broker does not report it here.'],
    ]}><Go to="/infrastructure/streaming">Open streaming details</Go></Block>;
    case 'transactions.onchain': case 'transactions.offchain': case 'transactions.enriched': case 'alerts.critical': {
      const { topic, groups } = offsets(kafka, node.id);
      return <Block title="Topic" facts={[
        ['Partitions', topic && topic.partitions.length], ['End offset', topic && topic.partitions.map((part) => count(part.end_offset) ?? 'unavailable').join(', ')],
        ...groups.map((part): Fact => [part.group.group_id, part.lag === null ? null : `Committed ${count(part.committed_offset)}, lag ${count(part.lag)}`]), ...sending(node.id),
      ]} note="An offset is a position in the log, not a number of stored messages."><Go to="/infrastructure/streaming">Open streaming details</Go></Block>;
    }
    case 'postgres': return <>
      <Block title="Records" facts={database ? ([['Events', 'transactions'], ['Sessions', 'sessions'], ['Feature vectors', 'enriched_transactions'], ['Predictions', 'predictions'], ['Alerts', 'alerts'], ['Audit proofs', 'audit_proofs'], ['Blocks collected', 'collected_blocks'], ['Orphaned events', 'orphaned_transactions']] as const)
        .map(([label, table]): Fact => [label, count(database.records[table])]) : [['Records', null]]} note="Rows per table, including any historical revisions." />
      <Block title="Relay and checkpoint" facts={[
        ['Outbox waiting', database ? count(database.outbox.reduce((total, item) => total + item.pending, 0)) : null], ['Rejected messages', count(database?.rejected)],
        ['Checkpoint', database?.checkpoint && `Scanned ${count(database.checkpoint.scanned_block)}, published ${count(database.checkpoint.published_block)}, revision ${database.checkpoint.revision}`],
        ['Server version', database?.version], ['Server started', <Time value={database?.started_at} />], ['Migrations', database?.migrations.join(', ')],
      ]} /></>;
    case 'collector': return <Block title="Collection" facts={[
      ['Input', 'DeFiPlatform events over RPC'], ['Output', 'transactions.onchain'], ['Events collected', count(stage('collection')?.count)], ['Last event stored', <Time value={stage('collection')?.last_at} />],
      ['Behind the chain', behind === null ? null : `${count(behind)} blocks`], ...sending('transactions.onchain'),
    ]} note="Only the collector writes this topic, so its outbox rows are its own output." />;
    case 'session-producer': return <Block title="Sessions" facts={[
      ['Input', 'data/simulations/*/sessions.jsonl'], ['Output', 'transactions.offchain'], ['Sessions published', database ? count((outbox('transactions.offchain')?.stored ?? 0) - (outbox('transactions.offchain')?.pending ?? 0)) : null], ...sending('transactions.offchain'),
    ]} />;
    case 'enricher': return <Block title="Enrichment" facts={[
      ['Input', 'transactions.onchain, transactions.offchain'], ['Output', 'transactions.enriched'], ['Events enriched', count(stage('features')?.count)], ['Waiting', count(stage('features')?.pending)],
      ['Last enriched', <Time value={stage('features')?.last_at} />], ...consumer, ...sending('transactions.enriched'),
    ]} />;
    case 'ml-worker': return <Block title="Inference" facts={[
      ['Input', 'transactions.enriched'], ['Output', 'alerts.critical'], ['Model', database && (Object.entries(database.model_versions).map(([name, n]) => `${name} (${count(n)} predictions)`).join(', ') || 'No predictions')],
      ['Thresholds', database && (database.thresholds.map(([elevated, critical]) => `Elevated ${elevated}, critical ${critical}`).join('; ') || 'No predictions')],
      ['Severities', database && `${count(database.severities.NORMAL)} normal, ${count(database.severities.ELEVATED)} elevated, ${count(database.severities.CRITICAL)} critical`],
      ['Last prediction', <Time value={stage('inference')?.last_at} />], ...consumer, ...sending('alerts.critical'),
    ]} note="Model and thresholds are read from the stored predictions."><Report missing={stage('inference')?.pending ?? null} /></Block>;
    case 'audit-worker': { const proofs = database?.proofs; return <Block title="Audit" facts={[
      ['Input', 'alerts.critical'], ['Critical alerts', count(database?.severities.CRITICAL)], ['Confirmed anchors', proofs && count(proofs.CONFIRMED ?? 0)],
      ['Waiting', count(stage('anchoring')?.pending)], ['Failed or conflicting', proofs && `${count(proofs.FAILED ?? 0)} failed, ${count(proofs.CONFLICT ?? 0)} conflicting, ${count(proofs.ANCHOR_ORPHANED ?? 0)} orphaned`],
      ['To be retried', count(database?.retryable_proofs)], ['Last confirmed', <Time value={stage('anchoring')?.last_at} />], ...consumer,
    ]} note="A stored confirmation is not a new verification." />; }
    case 'evidence-files': return <Block title="Evidence" facts={[['Recorded files', count(stage('evidence')?.count)], ['Waiting', count(stage('evidence')?.pending)], ['Last recorded', <Time value={stage('evidence')?.last_at} />]]} note="Counted from the audit records. The folder itself is not listed here." />;
    case 'simulation-runner': return <Block title="Jobs" facts={[
      ['Running or queued', database ? `${count(database.jobs.RUNNING)} running, ${count(database.jobs.QUEUED)} queued` : null], ['Finished', database ? `${count(database.jobs.SUCCEEDED)} succeeded, ${count(database.jobs.FAILED)} failed` : null],
      ['Lab receipts', count(stage('execution')?.count)], ['Last receipt', <Time value={stage('execution')?.last_at} />],
    ]} note="A failed job includes operations that the contract rejected on purpose." />;
    case 'api': return <Block title="Checks made by this service" facts={status ? Object.entries(status.sources).map(([name, item]): Fact => [name, item.ok ? `Answered in ${formatMs(item.elapsed_ms)}` : item.error]) : [['Checks', null]]}
      note="Time for one complete check, which can hold several requests. The running time is known only since the API started."><Facts items={[['API started', <Time value={status?.api_started_at} />]]} /></Block>;
    default: return null;
  }
}

const links: Record<string, [string, string][]> = {
  sentinel: [['/', 'Open Live Overview']], postgres: [['/investigation', 'Browse stored transactions']], 'transactions.onchain': [['/transaction-network', 'Open transaction network']],
  'transactions.enriched': [['/ml-data-quality/data-quality', 'Open data quality']], 'session-producer': [['/ml-data-quality/data-quality', 'Open data quality']],
  anvil: [['/transaction-network', 'Open transaction network']], DeFiPlatform: [['/transaction-network', 'Open transaction network']],
  AuditRegistry: [['/blockchain-audit', 'Open Blockchain Audit']], 'audit-worker': [['/blockchain-audit', 'Open Blockchain Audit']], 'evidence-files': [['/blockchain-audit/proofs', 'Browse proofs and evidence']],
  'ml-worker': [['/ml-data-quality', 'Open ML & Data Quality'], ['/investigation?severity=CRITICAL', 'Investigate critical alerts']], 'alerts.critical': [['/investigation?severity=CRITICAL', 'Investigate critical alerts']],
  'simulation-runner': [['/transaction-lab', 'Open Transaction Lab']], enricher: [['/ml-data-quality/data-quality', 'Open data quality']], collector: [['/transaction-network', 'Open transaction network']],
};

function Deployment({ id, topology }: { id: string; topology: View['topology'] }) {
  const container = topology.containers[id];
  const check = container.health_check;
  return (
    <Block title="Configured deployment" note="From the Compose files. An older container can still run an earlier build of the same image.">
      <Facts items={[
        ['Image', <code>{container.image}</code>],
        ['Networks', container.networks.map((name) => `${name}${topology.networks[name].internal ? ' (private)' : ''}`).join(', ')],
        ['Local address', container.ports.length ? container.ports.map((port) => `${port.host}:${port.published}`).join(', ') : 'Not published'],
        ['Storage', container.mounts.length ? <ul>{container.mounts.map((item) => <li key={item.target}>{item.source} <small>{item.type === 'volume' ? 'volume' : 'folder'}, {item.read_only ? 'read only' : 'writable'}</small></li>)}</ul> : 'None'],
        ['Starts after', Object.keys(container.starts_after).join(', ') || 'No dependency'],
        ['Docker check', check && `Every ${check.interval_seconds} s, ${check.retries} retries. Its result is not visible to the API.`],
      ]} />
    </Block>
  );
}

export function Inspector({ selected, view, onSelect }: { selected: string; view: View; onSelect: (id: string) => void }) {
  const { topology, status, stale } = view;
  const node = topology.nodes.find(({ id }) => id === selected);
  const edge = topology.edges.find(({ id }) => id === selected);
  const name = (id: string) => topology.nodes.find((item) => item.id === id)!.label;
  const close = <button type="button" className="icon-button" aria-label="Clear selection" onClick={() => onSelect('')}><X size={16} aria-hidden="true" /></button>;

  if (edge) return (
    <aside className="panel infra-inspector" aria-label="Selected connection">
      <div className="net-panel-header"><div><small>{edgeLabels[edge.kind]}</small><h2>{name(edge.source)} {edge.two_way ? '↔' : '→'} {name(edge.target)}</h2></div>{close}</div>
      <div className="infra-columns">
        <Block title={edge.label}><p className="inv-text">{edge.detail}</p><p className="net-note">Implemented in <code>{edge.code}</code>. The line shows a connection that the code uses, not traffic at this moment.</p></Block>
        <Block title="Ends"><Ends edge={edge} name={name} onSelect={onSelect} /></Block>
      </div>
    </aside>
  );
  if (!node) return (
    <aside className="panel infra-inspector is-empty" aria-label="Selected component"><p className="inv-text">Select a component or a connection to inspect it.</p></aside>
  );
  const observed = status?.services[node.id];
  const source = status && sources[node.id] ? status.sources[sources[node.id]] : undefined;
  const inside = new Set([node.id, ...topology.nodes.filter(({ parent }) => parent === node.id).map(({ id }) => id)]);
  const related = topology.edges.filter((item) => inside.has(item.source) || inside.has(item.target));
  return (
    <aside className="panel infra-inspector" aria-label="Selected component" data-selected={node.id}>
      <div className="net-panel-header">
        <div><small>{groupLabels[node.group]} · {kindLabels[node.kind]}{node.service ? '' : ' · logical part, not a container'}</small><h2>{node.label}</h2></div>
        <span className="infra-actions">{node.service && <StateBadge state={shownState(status, node.id, stale)} />}{close}</span>
      </div>
      <p className="inv-text">{node.role}{node.parent && ` It lives inside ${name(node.parent)}.`}</p>
      <div className="infra-columns">
        {node.service && <Block title="Observed health" note={node.kind === 'WORKER' ? 'This shows that the process runs, not that the worker is completely healthy. Waiting work, failures and lag show how it does its job.' : undefined} facts={[
          ['Service', <code>{node.id}</code>], ['State', observed ? `${observed.reason}${stale ? ' This is the last known result.' : ''}` : 'Not observed yet.'], ['Observed through', observed?.basis], ['Checked', <Time value={observed?.observed_at} />],
          ['Last healthy', <Time value={observed?.last_healthy_at} none="Not since the API started" />],
          ...(observed?.last_activity_at ? [['Last query', <Time value={observed.last_activity_at} />] as Fact] : []), ...(source ? [['Check duration', formatMs(source.elapsed_ms)] as Fact] : []),
        ]} />}
        <Specific node={node} view={view} />
        {durations[node.id] && <Durations key={node.id} id={node.id} />}
        {node.service && <Deployment id={node.id} topology={topology} />}
        <Block title="Connections">
          <ul className="infra-links">{related.map((item) => (
            <li key={item.id}><button type="button" className="net-link" onClick={() => onSelect(item.id)}>{name(item.source)} {item.two_way ? '↔' : '→'} {name(item.target)}</button><small>{edgeLabels[item.kind]} · {item.label}</small></li>
          ))}</ul>
        </Block>
      </div>
      {links[node.id] && <div className="infra-actions">{links[node.id].map(([to, label]) => <Go key={to} to={to}>{label}</Go>)}</div>}
    </aside>
  );
}

function Ends({ edge, name, onSelect }: { edge: TopologyEdge; name: (id: string) => string; onSelect: (id: string) => void }) {
  return <ul className="infra-links">{[edge.source, edge.target].map((id) => <li key={id}><button type="button" className="net-link" onClick={() => onSelect(id)}>{name(id)}</button></li>)}</ul>;
}
