import type { ReactNode } from 'react';
import { Link, useLocation } from 'react-router-dom';
import { Badge } from '../../components/Monitor';
import { exactTime } from '../../lib/format';
import type { ObservedState, Status, Topology } from './api';
import { stateLabels, stateTones } from './model';

export interface View { topology: Topology; status?: Status; stale: boolean }

export const StateBadge = ({ state }: { state: ObservedState }) => <Badge tone={stateTones[state]}>{stateLabels[state]}</Badge>;

/** Facts with one rule for gaps: a missing value reads "Unavailable", never zero. */
export function Facts({ items }: { items: [string, ReactNode][] }) {
  return <dl>{items.map(([name, value]) => (
    <div key={name} data-fact={name}><dt>{name}</dt><dd>{value === null || value === undefined ? <span className="text-dim">Unavailable</span> : value}</dd></div>
  ))}</dl>;
}

export const Time = ({ value, none = 'None recorded' }: { value: string | null | undefined; none?: string }) =>
  value === undefined ? <span className="text-dim">Unavailable</span> : value ? <time dateTime={value}>{exactTime(value).replace(/\.\d+ UTC/, ' UTC')}</time> : <>{none}</>;

/** Opens another workspace, with a way back to this page. */
export function Go({ to, children, className = 'button' }: { to: string; children: ReactNode; className?: string }) {
  const { pathname, search } = useLocation();
  return <Link className={className} to={to} state={{ from: `${pathname}${search}` }}>{children}</Link>;
}
export const eventPath = (id: string) => `/investigation/${encodeURIComponent(id)}`;
