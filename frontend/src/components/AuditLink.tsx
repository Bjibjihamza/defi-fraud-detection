import { Link, useLocation } from 'react-router-dom';
import { here, proofPath } from '../lib/navigation';

export function AuditLink({ alertId, className = 'button', children = 'Open audit proof', from }: {
  alertId: string; className?: string; children?: string; from?: string;
}) {
  return <Link className={className} to={proofPath(alertId)} state={here(useLocation(), from)}>{children}</Link>;
}
