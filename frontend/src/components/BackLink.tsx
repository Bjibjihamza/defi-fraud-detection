import { ArrowLeft } from 'lucide-react';
import { Link, useLocation } from 'react-router-dom';
import { readOrigin } from '../lib/navigation';

const origins: [string, string][] = [
  ['/transaction-network', 'the graph'], ['/transaction-lab', 'the Lab'],
  ['/investigation/', 'the investigation'], ['/investigation', 'results'],
  ['/blockchain-audit/proofs/', 'the proof'], ['/blockchain-audit/proofs', 'proofs'],
  ['/blockchain-audit/lab', 'the Integrity Lab'], ['/blockchain-audit', 'Blockchain Audit'],
  ['/ml-data-quality', 'the model documentation'], ['/infrastructure', 'the infrastructure'],
];

/** Returns to the page that linked here, including its filters. Without an origin or a fallback there is no link. */
export function BackLink({ fallback }: { fallback?: string }) {
  const origin = readOrigin(useLocation().state);
  const from = origin?.from ?? fallback;
  if (!from) return null;
  const name = from === '/' ? 'Live Overview' : origins.find(([path]) => from.startsWith(path))?.[1] ?? 'the previous page';
  return <Link className="inv-back" to={from} state={origin?.back}><ArrowLeft size={14} aria-hidden="true" /> Back to {name}</Link>;
}
