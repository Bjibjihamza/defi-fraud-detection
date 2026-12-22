import { Maximize2, Minimize2, Minus, Plus, RotateCcw, Scan } from 'lucide-react';
import { useEffect, useLayoutEffect, useRef } from 'react';
import { createGraph } from './graph';
import type { GraphLink, GraphNode } from './model';

export function NetworkGraph({ nodes, links, selected, related, focus, added, stamp, expanded, onExpand, onSelect }: {
  nodes: GraphNode[]; links: GraphLink[]; selected: string; related: Set<string>; focus: boolean;
  added: string[]; stamp: number; expanded: boolean; onExpand: () => void; onSelect: (id: string) => void;
}) {
  const svg = useRef<SVGSVGElement>(null);
  const graph = useRef<ReturnType<typeof createGraph> | null>(null);
  const select = useRef(onSelect);
  select.current = onSelect;

  useLayoutEffect(() => {
    const created = createGraph(svg.current!, (id) => select.current(id));
    graph.current = created;
    return () => { created.destroy(); graph.current = null; };
  }, []);
  useEffect(() => { graph.current?.update(nodes, links); }, [nodes, links]);
  useEffect(() => { graph.current?.highlight(selected, focus, related); }, [nodes, links, selected, focus, related]);
  useEffect(() => { graph.current?.pulse(added, stamp); }, [links, added, stamp]);

  const controls = [
    { label: 'Zoom in', icon: Plus, run: () => graph.current?.zoomBy(1.35) },
    { label: 'Zoom out', icon: Minus, run: () => graph.current?.zoomBy(1 / 1.35) },
    { label: 'Fit to view', icon: Scan, run: () => graph.current?.fit() },
    { label: 'Reset layout', icon: RotateCcw, run: () => graph.current?.reset() },
    { label: expanded ? 'Exit expanded view' : 'Expand workspace', icon: expanded ? Minimize2 : Maximize2, run: onExpand },
  ];
  return (
    <div className="net-canvas">
      <svg ref={svg} role="group" aria-label="Transaction network graph" />
      <div className="net-controls" role="toolbar" aria-label="Graph view">
        {controls.map(({ label, icon: Icon, run }) => (
          <button key={label} type="button" className="icon-button" aria-label={label} title={label} onClick={run}>
            <Icon size={16} aria-hidden="true" />
          </button>
        ))}
      </div>
    </div>
  );
}
