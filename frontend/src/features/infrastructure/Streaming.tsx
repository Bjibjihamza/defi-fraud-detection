import { EmptyState, Panel } from '../../components/Monitor';
import { formatCount } from '../../lib/format';
import { Table } from '../ml/parts';
import type { Group } from './api';
import { Facts, Go, StateBadge, Time } from './parts';
import type { View } from './parts';
import { shownState } from './model';

const uses: Record<string, [string, string]> = {
  'transactions.onchain': ['Blockchain collector', 'Event ingestion'], 'transactions.offchain': ['Session producer', 'Session ingestion'],
  'transactions.enriched': ['Enrichment worker', 'Input of ML inference'], 'alerts.critical': ['ML inference worker', 'Input of the audit'],
};
const Value = ({ value }: { value: number | null | undefined }) => value === null || value === undefined ? <span className="text-dim">Unavailable</span> : <>{formatCount(value)}</>;

export function Streaming({ view }: { view: View }) {
  const { status, stale, topology } = view;
  const { kafka, database } = status ?? {};
  if (!status) return <div className="panel inv-waiting"><EmptyState>No observation has arrived yet.</EmptyState></div>;
  const readers = (topic: string) => (kafka?.groups ?? []).flatMap((group: Group) => group.partitions.filter((part) => part.topic === topic).map((part) => ({ ...part, group })));
  return (
    <div className="inv-stack">
      <Panel id="infra-broker" title="Broker" subtitle="Read from Kafka metadata. No message is consumed and no consumer group is created." action={<StateBadge state={shownState(status, 'kafka', stale)} />}>
        <div className="inv-body"><Facts items={[
          ['Brokers', kafka && formatCount(kafka.brokers)], ['Image', <code>{topology.containers.kafka.image}</code>], ['Internal topics', kafka && (kafka.internal_topics.join(', ') || 'None')],
          ['Other consumer groups', kafka?.other_groups ? kafka.other_groups.join(', ') || 'None' : null], ['Rejected messages', database ? `${formatCount(database.rejected)} recorded in PostgreSQL` : null], ['Checked', <Time value={status.sources.kafka.observed_at} />],
          ...(status.sources.kafka.ok ? [] : [['Last answer', <Time value={status.sources.kafka.last_success_at} none="None since the API started" />] as [string, React.ReactNode]]),
        ]} /></div>
      </Panel>
      {!kafka ? <div className="panel inv-waiting"><EmptyState>Kafka is unavailable. Offsets and lag are unknown, not zero.</EmptyState></div> : <>
        <Panel id="infra-topics" title="Topics" subtitle="Offsets are positions in a partition. Their difference is an offset range, not a count of stored messages.">
          <Table label="Kafka topics" head={['Topic', 'Written by', 'Stage', 'Partition', 'First offset', 'End offset', 'Outbox waiting', 'Last published']}>
            {kafka.topics.flatMap((topic) => topic.partitions.map((part) => {
              const outbox = database?.outbox.find((item) => item.topic === topic.name);
              const [writer, stage] = uses[topic.stream ?? ''] ?? ['Unknown', 'Not part of the pipeline'];
              return <tr key={`${topic.name}-${part.partition}`} data-topic={topic.name}>
                <td><strong className="font-mono">{topic.name}</strong></td><td>{writer}</td><td>{stage}</td><td>{part.partition}{!part.has_leader && ' (no leader)'}</td>
                <td data-offset="start"><Value value={part.start_offset} /></td><td data-offset="end"><Value value={part.end_offset} /></td>
                <td><Value value={database ? outbox?.pending ?? 0 : null} /></td><td><Time value={database ? outbox?.last_sent_at ?? null : undefined} /></td>
              </tr>;
            }))}
          </Table>
        </Panel>
        <Panel id="infra-groups" title="Consumer groups" subtitle="Lag is the end offset minus the committed offset: the positions that the group has not committed yet.">
          <Table label="Kafka consumer groups" head={['Group', 'Service', 'State', 'Members', 'Topic', 'Committed offset', 'End offset', 'Lag']}>
            {kafka.topics.flatMap((topic) => readers(topic.name)).map((part) => (
              <tr key={`${part.group.group_id}-${part.topic}`} data-group={part.group.group_id} data-reads={part.topic}>
                <td><strong className="font-mono">{part.group.group_id}</strong></td><td><Go className="net-link" to={`/infrastructure?focus=${part.group.service}`}>{part.group.service}</Go></td>
                <td>{part.group.state ? part.group.state[0] + part.group.state.slice(1).toLowerCase() : <Value value={null} />}</td><td><Value value={part.group.members} /></td><td className="font-mono">{part.topic}</td>
                <td data-offset="committed"><Value value={part.committed_offset} /></td><td><Value value={part.end_offset} /></td><td data-offset="lag"><Value value={part.lag} /></td>
              </tr>
            ))}
          </Table>
          <div className="inv-body"><p className="net-note">Delivery is at least once, so a message can be sent twice after an interruption. Consumers ignore the copy.</p></div>
        </Panel>
      </>}
    </div>
  );
}
