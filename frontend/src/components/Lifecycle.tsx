import { Check, Circle, CircleAlert, CircleHelp, CircleMinus } from 'lucide-react';
import { exactTime, formatDuration } from '../lib/format';
import { Badge } from './Monitor';
import type { Tone } from './Monitor';

export type StageId =
  'submitted' | 'mined' | 'collected' | 'correlated' | 'features' | 'prediction' | 'alert' | 'proof';
export type StageState =
  'PENDING' | 'COMPLETE' | 'FAILED' | 'INCOMPLETE' | 'NOT_APPLICABLE' | 'NOT_RECORDED';
export type Stages = Record<StageId, { state: StageState; at: string | null }>;

const states: Record<StageState, readonly [string, Tone, typeof Check]> = {
  COMPLETE: ['Complete', 'normal', Check], PENDING: ['Pending', 'muted', Circle],
  FAILED: ['Failed', 'critical', CircleAlert], INCOMPLETE: ['Incomplete', 'elevated', CircleAlert],
  NOT_APPLICABLE: ['Not applicable', 'muted', CircleMinus],
  NOT_RECORDED: ['Not recorded', 'muted', CircleHelp],
};
const stages: { id: StageId; label: string }[] = [
  { id: 'submitted', label: 'Transaction submitted' },
  { id: 'mined', label: 'Receipt obtained' },
  { id: 'collected', label: 'Blockchain event collected' },
  { id: 'correlated', label: 'Session correlated' },
  { id: 'features', label: 'Features computed' },
  { id: 'prediction', label: 'ML prediction produced' },
  { id: 'alert', label: 'Alert generated' },
  { id: 'proof', label: 'Audit proof confirmed' },
];

/** Observed stages only. Durations need two recorded times; nothing is inferred. */
export function Lifecycle({ values, notes = {}, durations = false }: {
  values: Stages; notes?: Partial<Record<StageId, string>>; durations?: boolean;
}) {
  let previous: string | null = null;
  return (
    <ol className="lab-timeline">
      {stages.map(({ id, label }) => {
        const { state, at } = values[id];
        const [text, tone, Icon] = states[state];
        const elapsed = durations && at && previous ? Date.parse(at) - Date.parse(previous) : null;
        if (at) previous = at;
        return <li key={id} data-stage={id}>
          <span className={`timeline-icon tone-${tone}`}><Icon size={13} aria-hidden="true" /></span>
          <span>{label}
            {at && <time dateTime={at}>{exactTime(at)}{elapsed !== null && elapsed >= 0 && ` · ${formatDuration(elapsed)} later`}</time>}
            {notes[id] && <small>{notes[id]}</small>}
          </span>
          <Badge tone={tone}>{text}</Badge>
        </li>;
      })}
    </ol>
  );
}
