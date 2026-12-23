import { curveLinear, curveStepBefore, line, scaleLinear } from 'd3';
import { useEffect, useRef, useState } from 'react';
import type { PointerEvent, ReactNode } from 'react';
import { percent, short } from './model';

function useWidth() {
  const ref = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(0);
  useEffect(() => {
    if (!ref.current) return;
    const observer = new ResizeObserver(([entry]) => setWidth(Math.round(entry.contentRect.width)));
    observer.observe(ref.current);
    return () => observer.disconnect();
  }, []);
  return [ref, width] as const;
}

function Tip({ x, width, children }: { x: number; width: number; children: ReactNode }) {
  return <div className="ml-tip" style={x > width / 2 ? { right: width - x + 12 } : { left: x + 12 }}>{children}</div>;
}

export function Legend({ items }: { items: { name: string; color: string; dash?: string; line?: boolean }[] }) {
  return (
    <ul className="ml-legend">{items.map(({ name, color, dash, line: isLine }) => (
      <li key={name}>{isLine
        ? <svg width="24" height="8" aria-hidden="true"><line x1="0" x2="24" y1="4" y2="4" stroke={color} strokeWidth="2.5" strokeDasharray={dash} /></svg>
        : <i style={{ background: color }} />}{name}</li>
    ))}</ul>
  );
}

export interface Series { key: string; name: string; color: string; dash?: string; points: [number, number][]; mark?: [number, number] }
const HEIGHT = 244;
const PAD = { left: 46, right: 14, top: 12, bottom: 24 };

/** Lines on one shared axis per direction. The pointer reads every series at the same x. */
export function LineChart({ label, x: xTitle, y: yTitle, xMax = 1, series, step = false, format = (value) => percent(value, 0), baseline, verticals = [] }: {
  label: string; x: string; y: string; xMax?: number; series: Series[]; step?: boolean; format?: (value: number) => string;
  baseline?: { name: string; from: [number, number]; to: [number, number] }; verticals?: { at: number; name: string }[];
}) {
  const [box, width] = useWidth();
  const [at, setAt] = useState<number | null>(null);
  const x = scaleLinear([0, xMax], [PAD.left, Math.max(PAD.left + 1, width - PAD.right)]);
  const y = scaleLinear([0, 1], [HEIGHT - PAD.bottom, PAD.top]);
  const path = line<[number, number]>(([value]) => x(value), ([, value]) => y(value)).curve(step ? curveStepBefore : curveLinear);
  const move = (event: PointerEvent<SVGSVGElement>) => {
    const value = x.invert(event.clientX - event.currentTarget.getBoundingClientRect().left);
    setAt(value >= 0 && value <= xMax ? value : null);
  };
  // The value drawn at this x: the end of the step, or the last point reached.
  const read = (points: [number, number][]) => (step ? points.find(([value]) => value >= at!) : points.filter(([value]) => value <= at!).at(-1)) ?? points.at(-1);
  return (
    <figure className="ml-chart">
      <div ref={box} className="ml-plot" style={{ height: HEIGHT }}>
        {width > 0 && (
          <svg width={width} height={HEIGHT} role="img" aria-label={label} onPointerMove={move} onPointerLeave={() => setAt(null)}>
            {y.ticks(5).map((tick) => (
              <g key={tick}><line className="ml-grid" x1={PAD.left} x2={width - PAD.right} y1={y(tick)} y2={y(tick)} />
                <text x={PAD.left - 7} y={y(tick) + 4} textAnchor="end">{percent(tick, 0)}</text></g>
            ))}
            {x.ticks(5).map((tick) => <text key={tick} x={x(tick)} y={HEIGHT - PAD.bottom + 17} textAnchor="middle">{format(tick)}</text>)}
            <text className="ml-axis" transform={`translate(11 ${(HEIGHT - PAD.bottom) / 2}) rotate(-90)`} textAnchor="middle">{yTitle}</text>
            {baseline && <line className="ml-baseline" x1={x(baseline.from[0])} y1={y(baseline.from[1])} x2={x(baseline.to[0])} y2={y(baseline.to[1])} />}
            {verticals.map(({ at: value, name }) => <line key={name} className="ml-vertical" x1={x(value)} x2={x(value)} y1={PAD.top} y2={HEIGHT - PAD.bottom}><title>{name}</title></line>)}
            {at !== null && <line className="ml-cursor" x1={x(at)} x2={x(at)} y1={PAD.top} y2={HEIGHT - PAD.bottom} />}
            {series.map(({ key, color, dash, points }) => <path key={key} data-series={key} d={path(points) ?? undefined} fill="none" stroke={color} strokeWidth="2" strokeDasharray={dash} />)}
            {series.map(({ key, color, mark }) => mark && <circle key={key} cx={x(mark[0])} cy={y(mark[1])} r="5" fill={color} className="ml-mark" />)}
          </svg>
        )}
        {at !== null && (
          <Tip x={x(at)} width={width}>
            <strong>{xTitle}: {format(at)}</strong>
            {series.map(({ key, name, color, points }) => <span key={key}><i style={{ background: color }} />{name}<b>{percent(read(points)?.[1], 1)}</b></span>)}
          </Tip>
        )}
      </div>
      <p className="ml-x">{xTitle}</p>
      <figcaption>
        <Legend items={series.map((item) => ({ ...item, line: true }))} />
        {baseline && <p className="net-note">Thin grey line: {baseline.name}.</p>}
      </figcaption>
    </figure>
  );
}

export interface Bars { name: string; color: string; counts: number[]; total: number }

/** Shares within each group, so groups of different sizes can be compared. The last bin is open. */
export function Histogram({ label, x: xTitle, edges, groups, open = true, marks = [] }: {
  label: string; x: string; edges: number[]; groups: Bars[]; open?: boolean; marks?: { at: number; name: string }[];
}) {
  const [box, width] = useWidth();
  const [bin, setBin] = useState<number | null>(null);
  const bins = edges.length - 1;
  const share = ({ counts, total }: Bars, index: number) => total ? counts[index] / total : 0;
  const top = Math.max(0.01, ...groups.flatMap((group) => group.counts.map((_, index) => share(group, index))));
  const y = scaleLinear([0, top], [HEIGHT - PAD.bottom, PAD.top]).nice(4);
  const slot = Math.max(0, width - PAD.left - PAD.right) / bins;
  const every = Math.max(1, Math.ceil(40 / Math.max(slot, 1)));
  const bar = Math.max(1, (slot - 3) / groups.length);
  const move = (event: PointerEvent<SVGSVGElement>) => {
    const index = Math.floor((event.clientX - event.currentTarget.getBoundingClientRect().left - PAD.left) / slot);
    setBin(index >= 0 && index < bins ? index : null);
  };
  return (
    <figure className="ml-chart">
      <div ref={box} className="ml-plot" style={{ height: HEIGHT }}>
        {width > 0 && (
          <svg width={width} height={HEIGHT} role="img" aria-label={label} onPointerMove={move} onPointerLeave={() => setBin(null)}>
            {y.ticks(4).map((tick) => (
              <g key={tick}><line className="ml-grid" x1={PAD.left} x2={width - PAD.right} y1={y(tick)} y2={y(tick)} />
                <text x={PAD.left - 7} y={y(tick) + 4} textAnchor="end">{percent(tick, y.domain()[1] < 0.04 ? 1 : 0)}</text></g>
            ))}
            {bin !== null && <rect className="ml-hover" x={PAD.left + bin * slot} width={slot} y={PAD.top} height={HEIGHT - PAD.bottom - PAD.top} />}
            {groups.map((group, position) => group.counts.map((count, index) => count > 0 && (
              <rect key={`${group.name}${index}`} x={PAD.left + index * slot + 1 + position * bar} width={Math.max(1, bar - 1)} fill={group.color}
                y={y(share(group, index))} height={Math.max(1, y(0) - y(share(group, index)))} />
            )))}
            {marks.map(({ at, name }) => {
              const next = edges.findIndex((edge) => edge >= at);
              const position = PAD.left + (next < 1 ? 0 : next - 1 + (at - edges[next - 1]) / (edges[next] - edges[next - 1])) * slot;
              return <line key={name} className="ml-vertical" x1={position} x2={position} y1={PAD.top} y2={HEIGHT - PAD.bottom}><title>{name}</title></line>;
            })}
            {edges.map((edge, index) => index % every === 0 && <text key={index} x={PAD.left + index * slot} y={HEIGHT - PAD.bottom + 17} textAnchor="middle">{short(edge)}</text>)}
            <text className="ml-axis" transform={`translate(11 ${(HEIGHT - PAD.bottom) / 2}) rotate(-90)`} textAnchor="middle">Share of group</text>
          </svg>
        )}
        {bin !== null && (
          <Tip x={PAD.left + (bin + 0.5) * slot} width={width}>
            <strong>{open && bin === bins - 1 ? `${short(edges[bin])} or more` : `${short(edges[bin])} to ${short(edges[bin + 1])}`}</strong>
            {groups.map((group) => <span key={group.name}><i style={{ background: group.color }} />{group.name}<b>{percent(share(group, bin), 1)} ({group.counts[bin]})</b></span>)}
          </Tip>
        )}
      </div>
      <p className="ml-x">{xTitle}</p>
      <figcaption><Legend items={groups.map(({ name, color, total }) => ({ name: `${name} (n = ${total.toLocaleString('en-US')})`, color }))} /></figcaption>
    </figure>
  );
}

/** 5th to 95th percentile as a line, the middle half as a box and the median as a tick. */
export function Quantiles({ label, rows, logarithmic, unit }: {
  label: string; rows: { name: string; color: string; count: number; values: number[] | null }[]; logarithmic: boolean; unit: string;
}) {
  const scale = (value: number) => logarithmic ? Math.log1p(value) : value;
  const top = Math.max(...rows.flatMap(({ values }) => values ? [scale(values[4])] : []), 0) || 1;
  const at = (value: number) => 100 * scale(value) / top;
  return (
    <div className="ml-quantiles" role="group" aria-label={label}>
      {rows.map(({ name, color, count, values }) => (
        <div key={name}>
          <span>{name}<small>n = {count.toLocaleString('en-US')}</small></span>
          {values ? <div title={`5% ${short(values[0])}, 25% ${short(values[1])}, median ${short(values[2])}, 75% ${short(values[3])}, 95% ${short(values[4])}`}>
            <i className="is-range" style={{ left: `${at(values[0])}%`, width: `${at(values[4]) - at(values[0])}%`, background: color }} />
            <i className="is-box" style={{ left: `${at(values[1])}%`, width: `max(3px, ${at(values[3]) - at(values[1])}%)`, background: color }} />
            <i className="is-median" style={{ left: `${at(values[2])}%` }} />
          </div> : <em>No values</em>}
          <b>{values ? short(values[2]) : '—'}</b>
        </div>
      ))}
      <p className="net-note">Line: 5th to 95th percentile. Box: middle half. Tick and number: median, in {unit}.{logarithmic && ' Logarithmic scale.'}</p>
    </div>
  );
}

/** A magnitude next to its number, for values from 0 to 1. */
export function Meter({ value, color = '#5f8dfa', text }: { value: number | null; color?: string; text: string }) {
  return <span className="ml-meter"><b>{text}</b><span aria-hidden="true"><i style={{ width: `${100 * Math.min(1, Math.max(0, value ?? 0))}%`, background: color }} /></span></span>;
}
