import { NavLink, Route, Routes, useLocation } from 'react-router-dom';
import { BackLink } from '../../components/BackLink';
import { EmptyState } from '../../components/Monitor';
import { Evaluation } from './Evaluation';
import { Explainability } from './Explainability';
import { Overview } from './Overview';
import { Quality } from './Quality';
import { Shift } from './Shift';
import { HOME } from './model';
import '../network/network.css';
import '../investigation/investigation.css';
import '../audit/audit.css';
import './ml.css';

const views = [['', 'Model overview'], ['evaluation', 'Evaluation'], ['data-quality', 'Data quality'], ['shift', 'Distribution shift'], ['explainability', 'Explainability']] as const;

export function MlCenter() {
  const state = useLocation().state as { from?: unknown } | null;
  return (
    <div className="net inv ml">
      <div className="page-intro"><div>{typeof state?.from === 'string' && <BackLink fallback="/" />}<h1>Machine Learning &amp; Data Quality</h1>
        <p>How the anomaly model was built, how well it did on synthetic test data, and where live data differs.</p></div></div>
      <nav className="net-modes aud-nav ml-nav" aria-label="Machine learning views">
        {views.map(([path, label]) => <NavLink key={path} to={`${HOME}${path && `/${path}`}`} end={!path}>{label}</NavLink>)}
      </nav>
      <Routes>
        <Route index element={<Overview />} />
        <Route path="evaluation" element={<Evaluation />} />
        <Route path="data-quality" element={<Quality />} />
        <Route path="shift" element={<Shift />} />
        <Route path="explainability" element={<Explainability />} />
        <Route path="*" element={<div className="panel inv-waiting"><EmptyState>This page does not exist.</EmptyState></div>} />
      </Routes>
    </div>
  );
}
