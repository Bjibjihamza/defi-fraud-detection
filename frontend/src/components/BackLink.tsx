import { ArrowLeft } from 'lucide-react';
import { Link, useLocation } from 'react-router-dom';

const origins: [string, string][] = [
  ['/transaction-network', 'the graph'], ['/transaction-lab', 'the Lab'],
  ['/investigation/', 'the investigation'], ['/investigation', 'results'],
  ['/blockchain-audit/proofs/', 'the proof'], ['/blockchain-audit/proofs', 'proofs'],
  ['/blockchain-audit/lab', 'the Integrity Lab'], ['/blockchain-audit', 'Blockchain Audit'],
  ['/ml-data-quality', 'the model documentation'], ['/infrastructure', 'the infrastructure'],
];

/** Returns to the page that linked here, including its filters. */
export function BackLink({ fallback }: { fallback: string }) {
  const state = useLocation().state as { from?: unknown } | null;
  const from = typeof state?.from === 'string' && /^\/(?!\/)/.test(state.from) ? state.from : fallback;
  const name = from === '/' ? 'Live Overview' : origins.find(([path]) => from.startsWith(path))?.[1] ?? 'the previous page';
  return <Link className="inv-back" to={from}><ArrowLeft size={14} aria-hidden="true" /> Back to {name}</Link>;
}
