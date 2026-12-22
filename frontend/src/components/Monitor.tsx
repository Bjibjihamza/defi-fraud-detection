import { AlertCircle, Check, Copy, Inbox } from 'lucide-react';
import type { ReactNode } from 'react';
import { useState } from 'react';
import type { Severity } from '../api/types';
import type { Resource } from '../api/client';
import { shortHex } from '../lib/format';

export type Tone = 'normal' | 'elevated' | 'critical' | 'chain' | 'muted';

export function Badge({ tone, children, dot = true }: {
  tone: Tone; children: ReactNode; dot?: boolean;
}) {
  return (
    <span className={`badge tone-${tone}`}>
      {dot && <span className="indicator-dot" aria-hidden="true" />}
      {children}
    </span>
  );
}

export function SeverityBadge({ severity }: { severity: Severity | null }) {
  const tone = severity ? severity.toLowerCase() as Tone : 'muted';
  const label = severity ? severity[0] + severity.slice(1).toLowerCase() : 'Unscored';
  return <Badge tone={tone}>{label}</Badge>;
}

export function Panel({ id, title, subtitle, action, className = '', children }: {
  id: string; title: string; subtitle?: string; action?: ReactNode;
  className?: string; children: ReactNode;
}) {
  return (
    <section className={`panel min-w-0 ${className}`} aria-labelledby={id}>
      <div className="panel-header">
        <div className="min-w-0">
          <h2 id={id}>{title}</h2>
          {subtitle && <p>{subtitle}</p>}
        </div>
        {action}
      </div>
      {children}
    </section>
  );
}

export function EmptyState({ children }: { children: ReactNode }) {
  return <div className="empty-state"><Inbox size={21} aria-hidden="true" /><p>{children}</p></div>;
}

export function LoadingState({ label, lines = 3 }: { label: string; lines?: number }) {
  return (
    <div className="loading-state" role="status" aria-label={label}>
      {Array.from({ length: lines }, (_, index) => <span key={index} aria-hidden="true" />)}
    </div>
  );
}

export function DataSection<T>({ resource, label, children }: {
  resource: Resource<T>; label: string; children: (data: T) => ReactNode;
}) {
  if (!resource.data && !resource.error) return <LoadingState label={`Loading ${label}`} />;
  return (
    <>
      {resource.error && (
        <p className="resource-error" role="status">
          <AlertCircle size={15} aria-hidden="true" />
          {resource.data ? 'Showing last available data.' : resource.error}
        </p>
      )}
      {resource.data && children(resource.data)}
    </>
  );
}

export function CopyHash({ value, label = 'hash', compact = false }: { value: string | null; label?: string; compact?: boolean }) {
  const [message, setMessage] = useState('');
  if (!value) return <span className="text-dim">—</span>;

  async function copy() {
    if (!value) return;
    try {
      await navigator.clipboard.writeText(value);
      setMessage('Copied');
    } catch {
      setMessage('Clipboard unavailable');
    }
  }

  return (
    <span className="hash-control">
      <button type="button" className="hash-button" title={value}
        aria-label={`Copy ${label} ${value}`} onClick={() => void copy()}>
        {!compact && <span className="font-mono">{shortHex(value)}</span>}
        {message === 'Copied' ? <Check size={13} /> : <Copy size={13} />}
      </button>
      <span className="sr-only" role="status">{message}</span>
    </span>
  );
}
