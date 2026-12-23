import { Link, useLocation } from 'react-router-dom';

export const proofPath = (alertId: string) => `/blockchain-audit/proofs/${alertId}`;

export function AuditLink({ alertId, className = 'button', children = 'Open audit proof' }: {
  alertId: string; className?: string; children?: string;
}) {
  const location = useLocation();
  return <Link className={className} to={proofPath(alertId)} state={{ from: `${location.pathname}${location.search}` }}>{children}</Link>;
}
