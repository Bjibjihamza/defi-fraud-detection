import {
  drag, select, symbol, symbolCircle, symbolCross, symbolDiamond, symbolSquare, symbolTriangle, zoom, zoomIdentity,
} from 'd3';
import type { ObservedState, TopologyEdge, TopologyNode } from './api';
import { labelPoint, narrow, roundedPath, route, spreadLabels, wide } from './layout';
import type { Layout, Place, Point } from './layout';
import { edgeLabels, groupLabels, kindLabels, stateLabels } from './model';

const NARROW = 640;
const PULSE = 2600;
export const shapes: Record<ObservedState, string> = {
  HEALTHY: symbol(symbolCircle, 62)()!, DEGRADED: symbol(symbolTriangle, 58)()!, UNAVAILABLE: symbol(symbolSquare, 58)()!,
  UNKNOWN: symbol(symbolCross, 50)()!, STALE: symbol(symbolDiamond, 52)()!,
};
// Small outlines on a 16 by 16 grid, one per kind of node.
const icons: Record<string, string> = {
  FRONTEND: 'M1.5,2.5h13v9h-13zM5,14.5h6M8,11.5v3', API: 'M5,3L1.5,8L5,13M11,3L14.5,8L11,13M9.5,2.5L6.5,13.5',
  WORKER: 'M8,5.2a2.8,2.8 0 1,0 .01,0M8,1v2.5M8,12.5V15M1,8h2.5M12.5,8H15M3,3l1.8,1.8M11.2,11.2L13,13M13,3l-1.8,1.8M4.8,11.2L3,13',
  CHAIN: 'M8,1.5L14,4.8V11.2L8,14.5L2,11.2V4.8ZM2,4.8L8,8L14,4.8M8,8V14.5', BROKER: 'M1.5,3.5h13M1.5,8h13M1.5,12.5h13M4,2v3M9,6.5v3M12,11v3',
  DATABASE: 'M2,4a6,2.4 0 1,0 12,0a6,2.4 0 1,0 -12,0V12a6,2.4 0 0,0 12,0V4M2,8a6,2.4 0 0,0 12,0', CONTRACT: '', TOPIC: '', FILES: 'M3.5,1.5h6l3.5,3.5v9.5h-9.5zM9.5,1.5v3.5h3.5',
};

/**
 * D3 owns the SVG. The drawing is built once per topology and layout. Later updates only
 * change classes and texts, so a new health state never moves or rebuilds anything.
 */
export function createGraph(svgElement: SVGSVGElement, onSelect: (id: string) => void) {
  const svg = select(svgElement);
  const reduced = window.matchMedia('(prefers-reduced-motion: reduce)');
  const defs = svg.append('defs');
  for (const kind of Object.keys(edgeLabels)) {
    defs.append('marker').attr('id', `infra-${kind}`).attr('viewBox', '0 0 10 10').attr('refX', 9).attr('refY', 5)
      .attr('markerWidth', 9).attr('markerHeight', 9).attr('markerUnits', 'userSpaceOnUse').attr('orient', 'auto-start-reverse')
      .append('path').attr('d', 'M0,1L10,5L0,9Z').attr('class', `infra-arrow kind-${kind}`);
  }
  const viewport = svg.append('g');
  const [groupLayer, cardLayer, edgeLayer, chipLayer, labelLayer] = ['groups', 'cards', 'edges', 'chips', 'labels'].map((name) => viewport.append('g').attr('data-layer', name));
  let nodes: TopologyNode[] = [];
  let edges: TopologyEdge[] = [];
  let layout: Layout | null = null;
  let places: Record<string, Place> = {};
  let [width, height] = [0, 0];
  let states: Record<string, ObservedState> = {};
  let marked = { selected: '', related: new Set<string>() };
  let middles = new Map<string, Point>();
  let timer = 0;

  const zooming = zoom<SVGSVGElement, unknown>().scaleExtent([0.25, 4])
    // One finger keeps scrolling the page. Two fingers zoom and pan the graph.
    .filter((event) => event.type.startsWith('touch') ? event.touches.length > 1 : !event.button && (event.type !== 'wheel' || event.ctrlKey || event.metaKey))
    .on('zoom', ({ transform }) => { viewport.attr('transform', transform.toString()); });
  svg.call(zooming).on('dblclick.zoom', null).on('click', () => onSelect(''));

  const all = () => viewport.selectAll<SVGGElement, TopologyNode>('.infra-node');
  const dragging = drag<SVGGElement, TopologyNode>().clickDistance(4).on('drag', (event, { id }) => {
    for (const name of [id, ...nodes.filter(({ parent }) => parent === id).map((child) => child.id)]) {
      places[name] = { ...places[name], x: places[name].x + event.dx, y: places[name].y + event.dy };
    }
    position();
  });

  function position() {
    if (!layout) return;
    const { routes } = layout;
    const lines = new Map(edges.map((edge) => [edge.id, route(places, edge.source, edge.target, routes[edge.id] ?? ['right', 0, [], 'left', 0])]));
    all().attr('transform', ({ id }) => `translate(${places[id].x},${places[id].y})`);
    edgeLayer.selectAll<SVGPathElement, TopologyEdge>('path').attr('d', ({ id }) => roundedPath(lines.get(id)!));
    middles = new Map([...lines].map(([id, points]) => {
      const offset = layout!.labels[id];
      const from = places[id.split('>')[0]];
      return [id, offset ? { x: from.x + offset[0], y: from.y + offset[1] } : labelPoint(points)];
    }));
    placeLabels();
  }

  /** Only highlighted connections have a visible label. These must not cover each other or leave the drawing. */
  function placeLabels() {
    const visible = edges.filter(({ id }) => middles.has(id) && marked.related.has(id));
    const at = spreadLabels(visible.map(({ id, label }) => ({ id, ...middles.get(id)!, width: label.length * 6.2 })), layout!.width);
    labelLayer.selectAll<SVGTextElement, TopologyEdge>('text').attr('x', ({ id }) => at.get(id)?.x ?? 0).attr('y', ({ id }) => at.get(id)?.y ?? 0);
  }

  const press = (event: KeyboardEvent, { id }: { id: string }) => {
    if (event.key !== 'Enter' && event.key !== ' ') return;
    event.preventDefault();
    onSelect(id);
  };

  function draw() {
    if (!nodes.length || !width) return;
    layout = width < NARROW ? narrow : wide;
    places = Object.fromEntries(Object.entries(layout.places).map(([id, at]) => [id, { ...at }]));
    svg.classed('is-narrow', layout.name === 'narrow');
    const shown = nodes.filter(({ id }) => places[id]);

    const group = groupLayer.selectAll('g').data(layout.groups).join('g');
    group.selectAll('*').remove();
    group.append('rect').attr('class', 'infra-group').attr('rx', 12).attr('x', ({ x }) => x).attr('y', ({ y }) => y)
      .attr('width', (item) => item.width).attr('height', (item) => item.height);
    group.append('text').attr('class', 'infra-group-label').attr('x', ({ x }) => x + 11).attr('y', (item) => item.bottom ? item.y + item.height - 9 : item.y + 17)
      .text(({ id }) => groupLabels[id]);

    // Containers lie below the connections, and the topics and contracts inside them above.
    for (const [layer, inside] of [[cardLayer, false], [chipLayer, true]] as const) {
      const card = layer.selectAll<SVGGElement, TopologyNode>('g.infra-node').data(shown.filter(({ parent }) => (parent !== null) === inside), ({ id }) => id).join('g');
      card.selectAll('*').remove();
      card.attr('class', ({ kind, service }) => `infra-node kind-${kind} ${service ? 'is-service' : 'is-logical'}`).attr('data-node', ({ id }) => id)
        .attr('role', 'button').attr('tabindex', 0)
        .on('click', (event, { id }) => { event.stopPropagation(); onSelect(id); }).on('keydown', press).call(dragging);
      card.append('title');
      card.append('rect').attr('class', 'infra-shape').attr('rx', ({ service }) => service ? 9 : 15)
        .attr('x', ({ id }) => -places[id].width / 2).attr('y', ({ id }) => -places[id].height / 2)
        .attr('width', ({ id }) => places[id].width).attr('height', ({ id }) => places[id].height);
      const top = ({ id }: TopologyNode) => -places[id].height / 2;
      const left = ({ id }: TopologyNode) => -places[id].width / 2;
      const titled = card.filter(({ parent }) => !parent);
      titled.append('path').attr('class', 'infra-icon').attr('d', ({ kind }) => icons[kind]).attr('transform', (node) => `translate(${left(node) + 9},${top(node) + 10}) scale(.86)`);
      titled.append('text').attr('class', 'infra-label').attr('x', (node) => left(node) + 28).attr('y', (node) => top(node) + 21).text(({ label }) => label.replace(/^Blockchain c/, 'C').replace(/ (worker|dashboard)$/, ''));
      const service = card.filter((node) => node.service);
      service.append('path').attr('class', 'infra-state-shape').attr('transform', (node) => `translate(${left(node) + 16},${top(node) + 39})`);
      service.append('text').attr('class', 'infra-state').attr('x', (node) => left(node) + 28).attr('y', (node) => top(node) + 43);
      card.filter(({ service: isService, parent }) => !isService && !parent).append('text').attr('class', 'infra-kind').attr('x', (node) => left(node) + 28).attr('y', (node) => top(node) + 35).text('Local folder');
      card.filter(({ parent }) => parent !== null).append('text').attr('class', 'infra-chip-label').attr('dy', '.35em').text(({ id }) => id);
    }

    const edge = edgeLayer.selectAll<SVGGElement, TopologyEdge>('g').data(edges.filter(({ source, target }) => places[source] && places[target]), ({ id }) => id).join('g');
    edge.selectAll('*').remove();
    edge.attr('class', ({ kind }) => `infra-edge kind-${kind}`).attr('data-edge', ({ id }) => id).attr('role', 'button').attr('tabindex', 0)
      .attr('aria-label', ({ source, target, kind, label }) => `${edgeLabels[kind]} from ${source} to ${target}: ${label}`)
      .on('click', (event, { id }) => { event.stopPropagation(); onSelect(id); }).on('keydown', press);
    edge.append('title').text(({ source, target, label, kind }) => `${source} → ${target}\n${edgeLabels[kind]}: ${label}`);
    edge.append('path').attr('class', 'infra-hit');
    edge.append('path').attr('class', 'infra-line').attr('marker-end', ({ kind }) => `url(#infra-${kind})`)
      .attr('marker-start', ({ kind, two_way }) => two_way ? `url(#infra-${kind})` : null);
    labelLayer.selectAll<SVGTextElement, TopologyEdge>('text').data(edge.data(), ({ id }) => id).join('text')
      .attr('class', 'infra-edge-label').attr('data-label', ({ id }) => id).text(({ label }) => label);
    position();
    paint();
    mark();
  }

  function paint() {
    const name = ({ id, label, kind, service }: TopologyNode) => `${label}, ${kindLabels[kind]}${service ? `, ${stateLabels[states[id] ?? 'UNKNOWN']}` : ', logical part, not a container'}`;
    all().attr('aria-label', name).attr('data-state', ({ id, service }) => service ? states[id] ?? 'UNKNOWN' : null).select('title').text(name);
    all().select('.infra-state-shape').attr('d', ({ id }) => shapes[states[id] ?? 'UNKNOWN']);
    all().select('.infra-state').text(({ id }) => stateLabels[states[id] ?? 'UNKNOWN']);
  }

  function mark() {
    const { selected, related } = marked;
    const active = related.size > 0;
    all().classed('is-selected', ({ id }) => id === selected).attr('aria-pressed', ({ id }) => id === selected)
      // A container stays visible around a highlighted topic or contract.
      .classed('is-dim', ({ id }) => active && !related.has(id) && !nodes.some((child) => child.parent === id && related.has(child.id)));
    edgeLayer.selectAll<SVGGElement, TopologyEdge>('g').classed('is-dim', ({ id }) => active && !related.has(id))
      .classed('is-related', ({ id }) => active && related.has(id)).classed('is-selected', ({ id }) => id === selected).attr('aria-pressed', ({ id }) => id === selected);
    labelLayer.selectAll<SVGTextElement, TopologyEdge>('text').classed('is-shown', ({ id }) => active && related.has(id));
    if (layout) placeLabels();
  }

  function fit(animate = true) {
    if (!layout || !width || !height) return;
    const boxes = Object.values(places);
    const left = Math.min(0, ...boxes.map((at) => at.x - at.width / 2 - 6));
    const right = Math.max(layout.width, ...boxes.map((at) => at.x + at.width / 2 + 6));
    const top = Math.min(0, ...boxes.map((at) => at.y - at.height / 2 - 6));
    const bottom = Math.max(layout.height, ...boxes.map((at) => at.y + at.height / 2 + 6));
    const scale = Math.min(1.6, Math.max(0.25, Math.min(width / (right - left), height / (bottom - top))));
    const target = zoomIdentity.translate(width / 2, height / 2).scale(scale).translate(-(left + right) / 2, -(top + bottom) / 2);
    if (animate && !reduced.matches) svg.transition().duration(300).call(zooming.transform, target);
    else svg.call(zooming.transform, target);
  }

  const observer = new ResizeObserver(([entry]) => {
    const { width: nextWidth, height: nextHeight } = entry.contentRect;
    if (Math.abs(nextWidth - width) < 1 && Math.abs(nextHeight - height) < 1) return;
    [width, height] = [nextWidth, nextHeight];
    zooming.extent([[0, 0], [width, height]]);
    if (!layout || layout !== (width < NARROW ? narrow : wide)) draw();
    fit(false);
  });
  observer.observe(svgElement);

  return {
    topology(nextNodes: TopologyNode[], nextEdges: TopologyEdge[]) { [nodes, edges] = [nextNodes, nextEdges]; draw(); fit(false); },
    states(next: Record<string, ObservedState>) { states = next; paint(); },
    highlight(selected: string, related: Set<string>) { marked = { selected, related }; mark(); },
    /** One short highlight for parts whose stored records just changed. */
    pulse(parts: string[]) {
      const changed = new Set(parts);
      window.clearTimeout(timer);
      const items = viewport.selectAll<SVGGElement, { id: string }>('.infra-node, .infra-edge').classed('is-active', false);
      void svgElement.getBoundingClientRect(); // Restart the CSS animation on a repeated change.
      items.classed('is-active', ({ id }) => changed.has(id));
      timer = window.setTimeout(() => items.classed('is-active', false), PULSE);
    },
    fit, reset() { draw(); fit(); },
    zoomBy: (factor: number) => { svg.transition().duration(reduced.matches ? 0 : 200).call(zooming.scaleBy, factor); },
    destroy() {
      window.clearTimeout(timer);
      observer.disconnect();
      svg.interrupt().on('.zoom', null).on('click', null).selectAll('*').remove();
    },
  };
}
