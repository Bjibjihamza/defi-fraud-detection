import { AlertCircle, Pause, Play, RefreshCw } from 'lucide-react';
import { useState } from 'react';
import { NavLink, Route, Routes, useLocation } from 'react-router-dom';
import { BackLink } from '../../components/BackLink';
import { Badge, EmptyState, LoadingState } from '../../components/Monitor';
import { formatClock } from '../../lib/format';
import { readOrigin } from '../../lib/navigation';
import { DeploymentView } from './DeploymentView';
import { HOME } from './model';
import { PerformanceView } from './PerformanceView';
import { Streaming } from './Streaming';
import { TopologyView } from './TopologyView';
import { REFRESH_SECONDS, STALE_SECONDS, useStatus, useTopology } from './useInfrastructure';
import '../network/network.css';
import '../investigation/investigation.css';
import '../audit/audit.css';
import '../ml/ml.css';
import './infrastructure.css';

const views = [['', 'Topology'], ['streaming', 'Streaming'], ['performance', 'Pipeline and performance'], ['deployment', 'Deployment']] as const;

export function InfrastructureCenter() {
  const { state } = useLocation();
  const [paused, setPaused] = useState(false);
  const { topology, error: topologyError } = useTopology();
  const { status, error, updatedAt, changes, latest, fetching, stale, refresh } = useStatus(paused);
  const mode = !status ? error ? ['Unavailable', 'critical'] as const : ['Connecting', 'muted'] as const
    : stale ? ['Stale', 'elevated'] as const : paused ? ['Paused', 'muted'] as const : error ? ['Retrying', 'elevated'] as const : ['Live', 'normal'] as const;
  const problem = topologyError || error;
  return (
    <div className="net inv ml infra">
      <div className="page-intro">
        <div>{!readOrigin(state)?.from.startsWith(HOME) && <BackLink />}<h1>Infrastructure Monitoring</h1><p>The deployed services, how they are connected, and what each one last reported.</p></div>
        <div className="overview-controls">
          <Badge tone={mode[1]}>{mode[0]}</Badge>
          <span className="refresh-clock" data-updated={updatedAt}>{updatedAt ? `Updated ${formatClock(updatedAt)} UTC` : 'No data yet'}</span>
          <button type="button" className="button" aria-pressed={paused} title={`Checks every ${REFRESH_SECONDS} seconds`} onClick={() => setPaused(!paused)}>
            {paused ? <Play size={14} aria-hidden="true" /> : <Pause size={14} aria-hidden="true" />}{paused ? 'Resume' : 'Pause'}
          </button>
          <button type="button" className="button" disabled={fetching} onClick={refresh}><RefreshCw size={14} aria-hidden="true" /> Refresh</button>
        </div>
      </div>
      {problem && <p className="overview-error" role="alert"><AlertCircle size={16} aria-hidden="true" />{problem}{status && ' The last answer stays visible.'}</p>}
      {stale && <p className="infra-stale" role="status">The last answer is more than {STALE_SECONDS} seconds old, so no service is shown as healthy.</p>}
      <nav className="net-modes aud-nav ml-nav" aria-label="Infrastructure views">
        {views.map(([path, label]) => <NavLink key={path} to={`${HOME}${path && `/${path}`}`} end={!path} state={state}>{label}</NavLink>)}
      </nav>
      {!topology ? (!topologyError && <div className="panel net-loading"><LoadingState label="Loading infrastructure topology" lines={5} /></div>) : (
        <Routes>
          <Route index element={<TopologyView view={{ topology, status, stale }} changes={changes} latest={latest} paused={paused} />} />
          <Route path="streaming" element={<Streaming view={{ topology, status, stale }} />} />
          <Route path="performance" element={<PerformanceView view={{ topology, status, stale }} paused={paused} />} />
          <Route path="deployment" element={<DeploymentView view={{ topology, status, stale }} />} />
          <Route path="*" element={<div className="panel inv-waiting"><EmptyState>This page does not exist.</EmptyState></div>} />
        </Routes>
      )}
    </div>
  );
}
