import { useEffect } from 'react';
import type { ReactNode } from 'react';
import { useLocation } from 'react-router-dom';
import { Badge, CopyHash } from '../../components/Monitor';
import { exactTime } from '../../lib/format';
import type { Resource } from '../../api/client';
import { useLabResource } from '../lab/useLab';
import type { Check, LiveCheck, Report } from './api';
import { checkState } from './model';

export function Segments<T extends string>({ label, options, value, onChange }: {
  label: string; options: Record<T, string>; value: T; onChange: (value: T) => void;
}) {
  return (
    <div className="net-modes" role="group" aria-label={label}>
      {(Object.entries(options) as [T, string][]).map(([key, name]) => (
        <button key={key} type="button" aria-pressed={key === value} onClick={() => onChange(key)}>{name}</button>
      ))}
    </div>
  );
}

export function Select<T extends string>({ label, options, value, onChange }: {
  label: string; options: Record<T, string>; value: T; onChange: (value: T) => void;
}) {
  return (
    <label className="ml-select">{label}
      <select value={value} onChange={(event) => onChange(event.target.value as T)}>
        {(Object.entries(options) as [T, string][]).map(([key, name]) => <option key={key} value={key}>{name}</option>)}
      </select>
    </label>
  );
}

/** Drops earlier results on an error, because the report behind them may have been rejected. */
export function useReport<T>(read: (signal: AbortSignal) => Promise<T>, interval: number): Resource<T> {
  const { data, error } = useLabResource(read, interval);
  return error ? { error } : { data };
}

export function Provenance({ report, children }: { report: Report; children?: ReactNode }) {
  return (
    <p className="ml-provenance">
      <span>Model <code>{report.model_version}</code></span>
      <span>Report built {exactTime(report.generated_at)}</span>
      <span>Report SHA-256 <CopyHash value={report.report_sha256} label="report checksum" /></span>
      {children}
    </p>
  );
}

/** Scrolls to the linked section once the content above it has its final height. */
export function useHash(ready: boolean) {
  const { hash } = useLocation();
  useEffect(() => {
    if (!ready || !hash) return;
    const frame = requestAnimationFrame(() => document.getElementById(hash.slice(1))?.scrollIntoView());
    return () => cancelAnimationFrame(frame);
  }, [ready, hash]);
}

export const Table = ({ label, head, children, className = '' }: { label: string; head: ReactNode[]; children: ReactNode; className?: string }) => (
  <div className="table-scroll" tabIndex={0} role="region" aria-label={label}>
    <table className={`data-table ml-table ${className}`}>
      <thead><tr>{head.map((title, index) => <th key={index} scope="col">{title}</th>)}</tr></thead>
      <tbody>{children}</tbody>
    </table>
  </div>
);

const number = (value: number) => value.toLocaleString('en-US');

export function CheckList({ checks, live }: { checks: (LiveCheck | Check)[]; live?: string }) {
  return (
    <ul className="ml-checks">{checks.map((check) => {
      const state = checkState(check);
      const recorded = 'evidence' in check && check.evidence === 'RECORDED';
      return (
        <li key={`${live ? 'live' : 'report'}-${check.id}`} data-check={check.id} data-state={state}>
          <div><strong>{check.title}</strong>
            <Badge tone={state === 'passed' ? 'normal' : state === 'empty' ? 'muted' : 'elevated'}>
              {state === 'passed' ? 'Passed' : state === 'empty' ? 'No records' : `${number(check.total - check.passed)} exception${check.total - check.passed === 1 ? '' : 's'}`}
            </Badge></div>
          <p><b>{number(check.passed)} of {number(check.total)}</b> {check.unit}{check.note && `. ${check.note}`}</p>
          <small>{live ? `Live check, ${exactTime(live)}` : recorded ? `Recorded result, file dated ${exactTime((check as Check).checked_at)}` : `Executed for the report, ${exactTime((check as Check).checked_at)}`} · {check.source}</small>
        </li>
      );
    })}</ul>
  );
}
