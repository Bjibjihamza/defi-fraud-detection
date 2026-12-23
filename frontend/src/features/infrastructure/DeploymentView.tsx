import { CopyHash, Panel } from '../../components/Monitor';
import { Table } from '../ml/parts';
import { Facts, Go } from './parts';
import type { View } from './parts';

export function DeploymentView({ view: { topology, status } }: { view: View }) {
  const entries = Object.entries(topology.containers);
  const members = (network: string) => entries.filter(([, item]) => item.kind === 'SERVICE' && item.networks.includes(network)).map(([name]) => name);
  const observed: Record<string, string | undefined> = { anvil: status?.chain?.client_version, postgres: status?.database?.version };
  return (
    <div className="inv-stack">
      <Panel id="infra-mode" title="Local deployment" subtitle="Docker Compose on one computer. Published ports accept local connections only.">
        <div className="inv-body"><Facts items={[
          ['Networks', <ul>{Object.entries(topology.networks).map(([name, item]) => <li key={name}><strong>{name}</strong> {item.internal ? 'Private, without outside access' : 'Bridge for the published pages'}. {members(name).join(', ')}</li>)}</ul>],
          ['Persistent volumes', <ul>{topology.volumes.map((name) => <li key={name}><code>{name}</code> {entries.filter(([, item]) => item.mounts.some((mount) => mount.type === 'volume' && mount.source === name)).map(([service]) => service).join(', ')}</li>)}</ul>],
          ['Local addresses', <ul>{entries.flatMap(([name, item]) => item.ports.map((port) => <li key={name}><code>{port.host}:{port.published}</code> {name}</li>))}</ul>],
          ['Chain', `Anvil, chain ${topology.chain_id}`],
          ['Contracts', topology.contracts && <ul>{Object.entries(topology.contracts).map(([name, item]) => <li key={name}>{name} <CopyHash value={item.address} label={`${name} address`} /></li>)}</ul>],
        ]} /></div>
      </Panel>
      <Panel id="infra-containers" title="Containers" subtitle="The configured image comes from the Compose files. The observed version is what the running service reports.">
        <Table label="Deployed containers" head={['Service', 'Configured image', 'Observed version', 'Networks', 'Local address', 'Storage']}>
          {entries.filter(([, item]) => item.kind === 'SERVICE').map(([name, item]) => (
            <tr key={name} data-container={name}><td><Go className="net-link" to={`/infrastructure?focus=${name}`}>{name}</Go></td><td><span className="font-mono">{item.image}</span></td>
              <td>{observed[name] ?? <span className="text-dim">Not reported</span>}</td><td>{item.networks.join(', ')}</td><td>{item.ports.map((port) => `${port.host}:${port.published}`).join(', ') || 'Not published'}</td>
              <td>{item.mounts.map((mount) => mount.source).join(', ') || 'None'}</td></tr>
          ))}
        </Table>
      </Panel>
      <Panel id="infra-jobs" title="Jobs and tools" subtitle="These are not running services, so they have no health state and are not in the graph.">
        <Table label="One-time jobs and tools" head={['Name', 'Type', 'Image', 'Runs after']}>
          {entries.filter(([, item]) => item.kind !== 'SERVICE').map(([name, item]) => (
            <tr key={name} data-job={name}><td>{name}</td><td>{item.kind === 'JOB' ? 'Runs once at start: schema, topics and checks' : 'Started by hand for deployment and campaigns'}</td><td className="font-mono">{item.image ?? 'Built locally'}</td><td>{Object.keys(item.starts_after).join(', ')}</td></tr>
          ))}
        </Table>
        <div className="inv-body"><p className="net-note">Applied database migrations: {status?.database?.migrations.join(', ') ?? 'unavailable'}.</p></div>
      </Panel>
    </div>
  );
}
