import { useMemo } from 'react';
import { DataSection, EmptyState } from '../../components/Monitor';
import { exactTime, formatCount, operationLabels } from '../../lib/format';
import type { Operation } from '../../api/types';
import { FEATURE_GROUPS, readFeature } from '../investigation/model';
import { STATIC, mlApi } from './api';
import { useReport } from './parts';

const definitions = Object.fromEntries(FEATURE_GROUPS.flatMap(({ features }) => features).map((item) => [item.key, item]));
const signed = (value: number) => `${value < 0 ? '−' : '+'}${Math.abs(value).toFixed(3)}`;

/** Exact Shapley values of the raw forest output. They do not add up to the 0–100 score. */
export function Attribution({ eventId, operation }: { eventId: string; operation: Operation }) {
  const read = useMemo(() => mlApi.explanation(eventId), [eventId]);
  const resource = useReport(read, STATIC);
  return (
    <DataSection resource={resource} label="model explanation">{({ state, contributions, background, raw_output: output, raw_cutoffs: cutoffs, generated_at }) => {
      if (state !== 'AVAILABLE' || !contributions || !background || output === null || !cutoffs) {
        return <EmptyState>Explanation unavailable. None has been computed for this prediction. Explanations are built offline, last on {exactTime(generated_at)}.</EmptyState>;
      }
      const shown = contributions.filter(({ contribution }) => Math.abs(contribution) >= 0.0005).sort((a, b) => Math.abs(b.contribution) - Math.abs(a.contribution));
      const largest = Math.max(...shown.map(({ contribution }) => Math.abs(contribution)), 1e-9);
      const name = operationLabels[operation].toLowerCase();
      return (
        <div className="inv-body ml-attribution">
          <p className="inv-text">Average raw output for {formatCount(background.events)} normal “{name}” validation events: <b>{background.mean_output.toFixed(3)}</b>. This event: <b data-raw={output}>{output.toFixed(3)}</b>. The bars divide the difference between the inputs. Computed {exactTime(generated_at)}.</p>
          <ul>{shown.map(({ feature, value, contribution }) => (
            <li key={feature} data-contribution={feature} data-value={contribution}>
              <span>{definitions[feature]?.label ?? feature}<small>{readFeature({ [feature]: value }, definitions[feature]).status === 'available' ? definitions[feature].format(value!) : 'Missing'}</small></span>
              <div aria-hidden="true"><i className={contribution < 0 ? 'is-lower' : 'is-higher'} style={{ width: `${50 * Math.abs(contribution) / largest}%` }} /></div>
              <b>{signed(contribution)}</b>
            </li>
          ))}</ul>
          <p className="ml-legend"><span><i className="is-lower" /> Lowers the raw output</span><span><i className="is-higher" /> Raises the raw output</span></p>
          <p className="net-note">The 0–100 score is a separate step. It ranks the raw output, with elevated above {cutoffs.elevated.toFixed(3)} and critical above {cutoffs.critical.toFixed(3)} for this operation. Contributions do not add up to the score, are not causes and are not evidence of fraud.
            {shown.length < contributions.length && ` ${contributions.length - shown.length} inputs with a contribution below 0.0005 are not listed.`}</p>
        </div>
      );
    }}</DataSection>
  );
}
