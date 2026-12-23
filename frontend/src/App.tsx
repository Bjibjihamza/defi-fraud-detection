import { lazy, Suspense } from 'react';
import { Route, Routes } from 'react-router-dom';
import { Shell } from './components/Shell';
import { LoadingState } from './components/Monitor';
import { DevelopmentPage } from './pages/DevelopmentPage';
import { destinations, unknownPage } from './routes';

const LiveOverview = lazy(async () => ({
  default: (await import('./features/overview/LiveOverview')).LiveOverview,
}));

const TransactionLab = lazy(async () => ({
  default: (await import('./features/lab/TransactionLab')).TransactionLab,
}));

const LiveNetwork = lazy(async () => ({
  default: (await import('./features/network/LiveNetwork')).LiveNetwork,
}));

const Investigation = lazy(async () => ({
  default: (await import('./features/investigation/InvestigationCenter')).InvestigationCenter,
}));

const BlockchainAudit = lazy(async () => ({
  default: (await import('./features/audit/AuditCenter')).AuditCenter,
}));

const MlQuality = lazy(async () => ({
  default: (await import('./features/ml/MlCenter')).MlCenter,
}));

const Infrastructure = lazy(async () => ({
  default: (await import('./features/infrastructure/InfrastructureCenter')).InfrastructureCenter,
}));

const implemented = ['/', '/transaction-lab', '/transaction-network', '/investigation', '/blockchain-audit', '/ml-data-quality', '/infrastructure'];

export function App() {
  return (
    <Routes>
      <Route element={<Shell />}>
        <Route index element={
          <Suspense fallback={<LoadingState label="Loading Live Overview" />}>
            <LiveOverview />
          </Suspense>
        } />
        <Route path="/transaction-lab" element={
          <Suspense fallback={<LoadingState label="Loading Transaction Lab" />}>
            <TransactionLab />
          </Suspense>
        } />
        <Route path="/transaction-network" element={
          <Suspense fallback={<LoadingState label="Loading Live Transaction Network" />}>
            <LiveNetwork />
          </Suspense>
        } />
        <Route path="/investigation/*" element={
          <Suspense fallback={<LoadingState label="Loading Investigation Center" />}>
            <Investigation />
          </Suspense>
        } />
        <Route path="/blockchain-audit/*" element={
          <Suspense fallback={<LoadingState label="Loading Blockchain Audit" />}>
            <BlockchainAudit />
          </Suspense>
        } />
        <Route path="/ml-data-quality/*" element={
          <Suspense fallback={<LoadingState label="Loading Machine Learning & Data Quality" />}>
            <MlQuality />
          </Suspense>
        } />
        <Route path="/infrastructure/*" element={
          <Suspense fallback={<LoadingState label="Loading Infrastructure Monitoring" />}>
            <Infrastructure />
          </Suspense>
        } />
        {destinations.filter(({ path }) => !implemented.includes(path)).map((destination) => (
          <Route key={destination.path} path={destination.path}
            element={<DevelopmentPage destination={destination} />} />
        ))}
        <Route path="*" element={<DevelopmentPage destination={unknownPage} />} />
      </Route>
    </Routes>
  );
}
