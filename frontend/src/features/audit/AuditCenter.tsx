import { NavLink, Navigate, Route, Routes, useSearchParams } from 'react-router-dom';
import { EmptyState } from '../../components/Monitor';
import { proofPath } from '../../components/AuditLink';
import { IntegrityLab } from './IntegrityLab';
import { Overview } from './Overview';
import { ProofDetails } from './ProofDetails';
import { Proofs } from './Proofs';
import '../network/network.css';
import '../investigation/investigation.css';
import './audit.css';

/** Keeps links of the form /blockchain-audit?alert=<id> working. */
function Home() {
  const alert = useSearchParams()[0].get('alert');
  return alert ? <Navigate replace to={proofPath(encodeURIComponent(alert))} /> : <Overview />;
}

const views = [['', 'Audit overview'], ['proofs', 'Proofs'], ['lab', 'Integrity Lab']] as const;

export function AuditCenter() {
  return (
    <div className="net inv aud">
      <div className="page-intro"><div><h1>Blockchain Audit</h1><p>Check stored alert evidence against the digests anchored on the local chain.</p></div></div>
      <nav className="net-modes aud-nav" aria-label="Blockchain Audit views">
        {views.map(([path, label]) => <NavLink key={path} to={`/blockchain-audit${path && `/${path}`}`} end={!path}>{label}</NavLink>)}
      </nav>
      <Routes>
        <Route index element={<Home />} />
        <Route path="proofs" element={<Proofs />} />
        <Route path="proofs/:alertId" element={<ProofDetails />} />
        <Route path="lab" element={<IntegrityLab />} />
        <Route path="*" element={<div className="panel inv-waiting"><EmptyState>This audit page does not exist.</EmptyState></div>} />
      </Routes>
    </div>
  );
}
