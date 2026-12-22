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
        {destinations.filter(({ path }) => path !== '/' && path !== '/transaction-lab').map((destination) => (
          <Route key={destination.path} path={destination.path}
            element={<DevelopmentPage destination={destination} />} />
        ))}
        <Route path="*" element={<DevelopmentPage destination={unknownPage} />} />
      </Route>
    </Routes>
  );
}
