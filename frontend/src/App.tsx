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

const implemented = ['/', '/transaction-lab', '/transaction-network', '/investigation'];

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
        {destinations.filter(({ path }) => !implemented.includes(path)).map((destination) => (
          <Route key={destination.path} path={destination.path}
            element={<DevelopmentPage destination={destination} />} />
        ))}
        <Route path="*" element={<DevelopmentPage destination={unknownPage} />} />
      </Route>
    </Routes>
  );
}
