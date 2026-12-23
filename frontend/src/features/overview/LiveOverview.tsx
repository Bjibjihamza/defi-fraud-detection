import { Activity, AlertTriangle, Box, Cpu, Layers3, RefreshCw, ShieldCheck } from 'lucide-react';
import type { LucideIcon } from 'lucide-react';
import type { Health, Metrics } from '../../api/types';
import { Badge, DataSection, Panel } from '../../components/Monitor';
import type { Tone } from '../../components/Monitor';
import { formatClock, formatCount } from '../../lib/format';
import { ActivityChart, SeverityChart } from './Charts';
import { Open, RecentAlerts, RecentProofs, RecentTransactions } from './Records';
import { REFRESH_SECONDS, useOverview } from './useOverview';
import type { Resource } from '../../api/client';

const metricsCards: { key: 'transactions' | 'predictions' | 'alerts' | 'confirmed_proofs'; label: string;
  icon: LucideIcon; tone: Tone; to: string; context: (metrics: Metrics) => string }[] = [
  { key: 'transactions', label: 'Canonical transactions', icon: Layers3, tone: 'chain', to: '/investigation',
    context: (m) => `${formatCount(m.operations.PAYMENT ?? 0)} payments` },
  { key: 'predictions', label: 'Predictions', icon: Cpu, tone: 'chain', to: '/ml-data-quality/shift',
    context: (m) => `${formatCount(m.severities.NORMAL ?? 0)} normal scores` },
  { key: 'alerts', label: 'Active alerts', icon: AlertTriangle, tone: 'elevated', to: '/investigation?view=alerts',
    context: (m) => `${formatCount(m.severities.CRITICAL ?? 0)} critical predictions` },
  { key: 'confirmed_proofs', label: 'Confirmed anchors', icon: ShieldCheck, tone: 'chain', to: '/blockchain-audit/proofs',
    context: (m) => `${formatCount(m.audit_retries_pending)} audit retries pending` },
];

const serviceLabels: Record<string, string> = {
  api: 'Monitoring API', postgres: 'PostgreSQL', kafka: 'Apache Kafka',
  anvil: 'Anvil RPC', simulation_runner: 'Simulation runner',
};
const serviceNode = (key: string) => `/infrastructure?focus=${key.replace('_', '-')}`;

function MetricCards({ resource }: { resource: Resource<Metrics> }) {
  return (
    <div className="metrics-grid" aria-label="Pipeline totals">
      {metricsCards.map(({ key, label, icon: Icon, tone, to, context }) => (
        <div className="panel metric-card" key={key} data-metric={key}>
          <div className="metric-label">
            <Open to={to}>{label}</Open>
            <span className={`metric-icon tone-${tone}`}><Icon size={17} strokeWidth={1.8} aria-hidden="true" /></span>
          </div>
          <div className="metric-value">
            {resource.data ? formatCount(resource.data[key]) : resource.error ? '—' : <span className="metric-skeleton" aria-label="Loading" />}
          </div>
          <span className="metric-caption">
            {resource.error ? (resource.data ? 'Last available reading' : 'Unavailable')
              : resource.data ? context(resource.data) : 'Loading'}
          </span>
        </div>
      ))}
    </div>
  );
}

function SystemHealth({ resource, metrics }: { resource: Resource<Health>; metrics?: Metrics }) {
  const reachability = resource.data
    ? Object.values(resource.data.services).filter(({ status }) => status === 'UP').length
    : undefined;

  return (
    <Panel id="infrastructure-title" title="Infrastructure status"
      subtitle="Which dependencies answer the API. This is not Docker health."
      action={resource.data && (
        <Badge tone={resource.error ? 'muted' : resource.data.status === 'UP' ? 'normal' : 'elevated'}>
          {resource.error ? 'Last result' : `${reachability}/${Object.keys(resource.data.services).length} reachable`}
        </Badge>
      )}>
      <DataSection resource={resource} label="infrastructure status">
        {(health) => {
          const lags = Object.values(health.kafka_lag);
          const lag = lags.length && lags.every((value) => value !== null)
            ? lags.reduce((sum, value) => sum + value, 0)
            : null;

          return (
            <>
              <dl className="health-details">
                <div><dt>Latest block</dt><dd>{formatCount(health.latest_block)}</dd></div>
                <div><dt>Published block</dt><dd>{formatCount(metrics?.checkpoint?.published_block)}</dd></div>
                <div><dt><Open to="/infrastructure/streaming">Kafka lag</Open></dt><dd>{formatCount(lag)}</dd></div>
              </dl>
              <ul className="health-list">
                {Object.entries(health.services).map(([key, service]) => (
                  <li key={key}>
                    <Open to={serviceNode(key)}>{serviceLabels[key] ?? key}</Open>
                    {service.detail && <small>{service.detail}</small>}
                    <Badge tone={service.status === 'UP' ? 'normal' : service.status === 'STALE' ? 'elevated' : 'critical'}>
                      {{ UP: 'Reachable', STALE: 'Stale', UNAVAILABLE: 'Unavailable' }[service.status]}
                    </Badge>
                  </li>
                ))}
              </ul>
              <p className="health-more"><Open to="/infrastructure">Open infrastructure monitoring</Open></p>
            </>
          );
        }}
      </DataSection>
    </Panel>
  );
}

export function LiveOverview() {
  const { overview, refreshing, refresh } = useOverview();
  const { metrics, health, transactions, alerts, proofs, checkedAt } = overview;
  const network = metrics.data?.network ?? health.data?.network;
  const errors = [metrics, health, transactions, alerts, proofs].filter(({ error }) => error).length;

  return (
    <div className="overview">
      <div className="page-intro">
        <div>
          <h1>Live Overview</h1>
          <p>DeFi activity, experimental anomaly scores, and on-chain audit proofs.</p>
        </div>
        <div className="overview-controls">
          <span className="refresh-clock" title={`Automatically refreshes every ${REFRESH_SECONDS} seconds`}>
            {checkedAt ? `Checked ${formatClock(checkedAt)} UTC` : 'Connecting to the pipeline'}
          </span>
          <button type="button" className="button" onClick={refresh} disabled={refreshing}>
            <RefreshCw size={15} aria-hidden="true" /> Refresh
          </button>
        </div>
      </div>
      <section className="network-strip" aria-label="Active blockchain network">
        <span className="network-icon"><Box size={19} strokeWidth={1.7} aria-hidden="true" /></span>
        <div className="network-description">
          <strong>{network?.name ?? (checkedAt ? 'Network unavailable' : 'Connecting to Anvil')}</strong>
          {network && <span>Chain ID <span className="font-mono">{network.chain_id}</span></span>}
        </div>
        <div className="network-block">
          <span>{health.error ? 'Last known block' : 'Latest block'}</span><strong className="font-mono">{formatCount(health.data?.latest_block)}</strong>
        </div>
        <div className="network-reachability">
          {health.error
            ? <Badge tone="elevated">Health unavailable</Badge>
            : health.data
              ? <Badge tone={health.data.status === 'UP' ? 'normal' : 'elevated'}>
                  {health.data.status === 'UP' ? 'Dependencies reachable' : 'Degraded'}
                </Badge>
              : <Badge tone="muted">Checking dependencies</Badge>}
        </div>
      </section>
      {errors > 0 && (
        <div role="alert" className="overview-error">
          <AlertTriangle size={18} aria-hidden="true" />
          <span>{errors === 5
            ? 'The monitoring API is unavailable. Retrying automatically.'
            : 'Some monitoring data could not be refreshed. Affected sections are marked below.'}</span>
        </div>
      )}
      <MetricCards resource={metrics} />
      <div className="overview-grid chart-grid">
        <ActivityChart resource={metrics} />
        <SeverityChart resource={metrics} />
      </div>
      <div className="overview-grid">
        <RecentTransactions resource={transactions} decimals={network?.token_decimals} />
        <RecentAlerts resource={alerts} />
      </div>
      <div className="overview-grid">
        <RecentProofs resource={proofs} />
        <SystemHealth resource={health} metrics={metrics.data} />
      </div>
      <footer className="overview-footer">
        <Activity size={15} aria-hidden="true" />
        <span>Experimental risk scores support investigation. They do not establish fraud.</span>
      </footer>
    </div>
  );
}
