import { ArrowLeft } from 'lucide-react';
import { Link } from 'react-router-dom';
import { Badge } from '../components/Monitor';
import type { Destination } from '../routes';

export function DevelopmentPage({ destination }: { destination: Destination }) {
  const { title, description, icon: Icon } = destination;
  return (
    <>
      <div className="page-intro">
        <div>
          <h1>{title}</h1>
          {description && <p>{description}</p>}
        </div>
      </div>
      <div className="panel development-panel">
        <span className="development-icon tone-chain"><Icon size={26} aria-hidden="true" /></span>
        <h2>{description ? 'In development' : 'This route is unavailable'}</h2>
        {description && <Badge tone="muted" dot={false}>Planned for a later sub-phase</Badge>}
        <Link className="button" to="/"><ArrowLeft size={16} aria-hidden="true" /> Back to Live Overview</Link>
      </div>
    </>
  );
}
