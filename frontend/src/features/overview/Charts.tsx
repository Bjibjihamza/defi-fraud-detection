import { arc, pie } from 'd3';
import { useState } from 'react';
import {
  Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from 'recharts';
import type { Metrics, Operation, Severity } from '../../api/types';
import { DataSection, EmptyState, Panel } from '../../components/Monitor';
import { formatCount, operationLabels } from '../../lib/format';
import { activityWindow } from './activity';
import type { WindowHours } from './activity';
import type { Resource } from '../../api/client';

const operationColors: Record<Operation, string> = {
  PAYMENT: '#7996ff', LOAN_ISSUED: '#b798f5', LOAN_REPAID: '#50cbb6',
};
const severityColors: Record<Severity, string> = {
  NORMAL: '#51d5a2', ELEVATED: '#f1ba68', CRITICAL: '#f07788',
};
const severityLabels = { NORMAL: 'Normal', ELEVATED: 'Elevated', CRITICAL: 'Critical' } as const;
const tickLabel = new Intl.DateTimeFormat('en-GB', {
  timeZone: 'UTC', day: 'numeric', month: 'short', hour: '2-digit',
});
const hourLabel = new Intl.DateTimeFormat('en-GB', {
  timeZone: 'UTC', day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit',
});

export function ActivityChart({ resource }: { resource: Resource<Metrics> }) {
  const [range, setRange] = useState<WindowHours>(48);
  return (
    <Panel id="activity-title" title="Transaction activity" subtitle="Canonical events by block hour · UTC"
      action={
        <div className="segmented" role="group" aria-label="Activity window">
          {([24, 48] as const).map((value) => (
            <button type="button" key={value} aria-pressed={range === value} onClick={() => setRange(value)}>
              {value}h
            </button>
          ))}
        </div>
      }>
      <DataSection resource={resource} label="transaction activity">
        {(metrics) => {
          const hours = activityWindow(metrics.activity, range);
          if (!hours.length) return <EmptyState>No transaction activity has been indexed.</EmptyState>;
          return (
            <div className="chart-content">
              <div className="activity-chart" role="group" aria-label={`Transactions by operation over the latest ${range} indexed hours`}>
                <ResponsiveContainer width="100%" height="100%" minWidth={0}>
                  <BarChart data={hours} margin={{ left: 0, right: 7, top: 5, bottom: 0 }} barCategoryGap="29%">
                    <CartesianGrid vertical={false} stroke="#233246" strokeDasharray="3 5" />
                    <XAxis dataKey="time" tickFormatter={(value: number) => tickLabel.format(value)}
                      axisLine={false} tickLine={false} tick={{ fill: '#8496b2', fontSize: 11 }}
                      minTickGap={54} tickMargin={10} interval="preserveStartEnd" />
                    <YAxis allowDecimals={false} axisLine={false} tickLine={false}
                      tick={{ fill: '#8496b2', fontSize: 11 }} width={32} />
                    <Tooltip cursor={{ fill: '#25334f', opacity: 0.45 }}
                      contentStyle={{ background: '#111a2a', border: '1px solid #32445d', borderRadius: 8 }}
                      labelStyle={{ color: '#eaf0ff' }} labelFormatter={(value) => `${hourLabel.format(Number(value))} UTC`} />
                    {(Object.keys(operationColors) as Operation[]).map((operation) => (
                      <Bar key={operation} dataKey={operation} name={operationLabels[operation]}
                        stackId="operations" fill={operationColors[operation]} maxBarSize={25}
                        isAnimationActive={false} />
                    ))}
                  </BarChart>
                </ResponsiveContainer>
              </div>
              <ul className="chart-legend" aria-label="Transaction operations">
                {(Object.keys(operationColors) as Operation[]).map((operation) => (
                  <li key={operation}>
                    <span className="chart-key" style={{ background: operationColors[operation] }} aria-hidden="true" />
                    {operationLabels[operation]}
                  </li>
                ))}
              </ul>
            </div>
          );
        }}
      </DataSection>
    </Panel>
  );
}

export function SeverityChart({ resource }: { resource: Resource<Metrics> }) {
  return (
    <Panel id="severity-title" title="Score distribution" subtitle="Predictions for canonical events">
      <DataSection resource={resource} label="score distribution">
        {(metrics) => {
          if (!metrics.predictions) return <EmptyState>No predictions have been recorded.</EmptyState>;
          const values = (Object.keys(severityColors) as Severity[]).map((severity) => ({
            severity, count: metrics.severities[severity] ?? 0,
          }));
          const slices = pie<(typeof values)[number]>()
            .sort(null).value(({ count }) => count).padAngle(0.045)(values.filter(({ count }) => count > 0));
          const ring = arc<(typeof slices)[number]>().innerRadius(50).outerRadius(65).cornerRadius(4);
          return (
            <div className="severity-body">
              <svg viewBox="0 0 146 146" className="severity-ring" role="img"
                aria-label={`Score distribution for ${metrics.predictions} predictions`}>
                <g transform="translate(73,73)">
                  <circle r="57.5" fill="none" stroke="var(--color-line)" strokeWidth="15" />
                  {slices.map((slice) => (
                    <path key={slice.data.severity} d={ring(slice) ?? undefined}
                      fill={severityColors[slice.data.severity]}>
                      <title>{`${severityLabels[slice.data.severity]}: ${slice.data.count}`}</title>
                    </path>
                  ))}
                  <text textAnchor="middle" y="-2" className="ring-total">{formatCount(metrics.predictions)}</text>
                  <text textAnchor="middle" y="17" className="ring-label">predictions</text>
                </g>
              </svg>
              <ul className="severity-legend">
                {values.map(({ severity, count }) => (
                  <li key={severity}>
                    <span className="chart-key" style={{ background: severityColors[severity] }} aria-hidden="true" />
                    <span>{severityLabels[severity]}</span>
                    <strong>{formatCount(count)}</strong>
                    <span className="severity-percent">{Math.round(100 * count / metrics.predictions)}%</span>
                  </li>
                ))}
              </ul>
            </div>
          );
        }}
      </DataSection>
    </Panel>
  );
}
