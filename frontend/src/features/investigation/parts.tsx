import type { ReactNode } from 'react';
import type { Location } from 'react-router-dom';
import { Badge, CopyHash } from '../../components/Monitor';
import type { Tone } from '../../components/Monitor';
import { formatScore } from '../../lib/format';
import { shortAddress } from '../network/model';
import { AUDIT, positionOnScale } from './model';
import type { AuditStatus } from './model';

const auditTones: Record<AuditStatus, Tone> = {
  CONFIRMED: 'chain', PENDING: 'muted', SUBMITTED: 'muted', FAILED: 'critical', ANCHOR_ORPHANED: 'elevated', NONE: 'muted',
};
export function AuditBadge({ status }: { status: AuditStatus }) {
  return status === 'NONE' ? <span className="text-dim">No proof</span> : <Badge tone={auditTones[status]}>{AUDIT[status]}</Badge>;
}

export const nameOf = (address: string, labels: Record<string, string>) => labels[address] ?? shortAddress(address);

export function Party({ address, labels }: { address: string; labels: Record<string, string> }) {
  return <span className="inv-party"><span>{nameOf(address, labels)}</span><CopyHash value={address} label="address" compact /></span>;
}

export function Row({ label, children }: { label: string; children: ReactNode }) {
  return <div><dt>{label}</dt><dd>{children}</dd></div>;
}

export function ScoreBar({ score, severity }: { score: number; severity: string }) {
  return (
    <span className={`inv-score risk-${severity}`}>
      <span aria-hidden="true"><i style={{ width: `${positionOnScale(score)}%` }} /></span>{formatScore(score)}
    </span>
  );
}

function Scale({ score, elevated, critical, low, label }: {
  score: number; elevated: number; critical: number; low: number; label: string;
}) {
  const at = (value: number) => positionOnScale(value, low);
  return (
    <div className="inv-scale">
      <small>{label}</small>
      <div className="inv-track">
        <i className="risk-NORMAL" style={{ left: 0, width: `${at(elevated)}%` }} />
        <i className="risk-ELEVATED" style={{ left: `${at(elevated)}%`, width: `${at(critical) - at(elevated)}%` }} />
        <i className="risk-CRITICAL" style={{ left: `${at(critical)}%`, right: 0 }} />
        <b style={{ left: `${at(score)}%` }} />
      </div>
      <div className="inv-ticks">
        <span style={{ left: 0 }}>{low}</span>
        {low > 0 && <><span style={{ left: `${at(elevated)}%` }}>{elevated}</span><span style={{ left: `${at(critical)}%` }}>{critical}</span></>}
        <span style={{ left: '100%' }}>{low > 0 ? '' : 100}</span>
      </div>
    </div>
  );
}

/** Full scale, plus a magnified top range because both thresholds sit close to 100. */
export function ScoreScale({ score, elevated, critical }: { score: number; elevated: number; critical: number }) {
  return (
    <div role="img" aria-label={`Risk score ${formatScore(score)} of 100. Elevated from ${elevated}, critical from ${critical}.`}>
      <Scale score={score} elevated={elevated} critical={critical} low={0} label="Full scale" />
      {score >= 90 && <Scale score={score} elevated={elevated} critical={critical} low={90} label="Magnified: 90 to 100" />}
    </div>
  );
}

export const here = (location: Location) => ({ from: `${location.pathname}${location.search}` });
export const eventPath = (id: string, revision: number, section?: string) =>
  `/investigation/${encodeURIComponent(id)}?revision=${revision}${section ? `&section=${section}` : ''}`;
