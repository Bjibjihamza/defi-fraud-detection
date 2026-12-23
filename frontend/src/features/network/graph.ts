import {
  drag, forceCollide, forceLink, forceManyBody, forceSimulation, forceX, forceY, select, zoom, zoomIdentity,
} from 'd3';
import type { Simulation, SimulationLinkDatum, SimulationNodeDatum } from 'd3';
import { curve } from './model';
import type { GraphLink, GraphNode } from './model';

type Body = GraphNode & SimulationNodeDatum & { x: number; y: number };
type Pair = SimulationLinkDatum<Body>;

const SETTLE_TICKS = 260;
const NARROW = 500;
const CONTROLS = 46; // Height kept free for the button row above the graph.
const risks = ['NORMAL', 'ELEVATED', 'CRITICAL', 'PENDING'];
const ARROWS = [1, 2, 3, 4, 5, 6, 7]; // One per rounded line width.
const arrowLength = (size: number) => 7 + size;

/**
 * D3 owns everything inside the SVG; React only passes data in. One simulation lives as long
 * as the page. Bodies are kept by address, so refreshes and filters never move known nodes.
 */
export function createGraph(svgElement: SVGSVGElement, onSelect: (id: string) => void) {
  const svg = select(svgElement);
  const reduced = window.matchMedia('(prefers-reduced-motion: reduce)');
  // The arrowhead grows with the line, so a thick edge still shows its direction.
  svg.append('defs').selectAll('marker').data(risks.flatMap((risk) => ARROWS.map((size) => ({ risk, size })))).join('marker')
    .attr('id', ({ risk, size }) => `arrow-${risk}-${size}`).attr('viewBox', '0 0 10 10').attr('refX', 0).attr('refY', 5)
    .attr('markerWidth', ({ size }) => arrowLength(size)).attr('markerHeight', ({ size }) => 6 + 2 * size)
    .attr('preserveAspectRatio', 'none').attr('markerUnits', 'userSpaceOnUse').attr('orient', 'auto')
    .append('path').attr('d', 'M0,0L10,5L0,10Z').attr('class', ({ risk }) => `net-arrow risk-${risk}`);
  const viewport = svg.append('g').attr('class', 'net-viewport');
  const edgeLayer = viewport.append('g');
  const labelLayer = viewport.append('g').attr('aria-hidden', 'true');
  const nodeLayer = viewport.append('g');

  // A phone gets a tighter, taller layout. The fitted graph is then larger and easier to read.
  const narrow = svgElement.clientWidth > 0 && svgElement.clientWidth < NARROW;
  svg.classed('is-narrow', narrow);

  const bodies = new Map<string, Body>();
  let shown: Body[] = [];
  let links: GraphLink[] = [];
  let width = 0;
  let height = 0;
  let fitted = false;
  let pulsed = 0;

  /** Keep each node together with its label clear of every other node and label. */
  function separateLabels() {
    const scale = narrow ? 1.5 : 1.1;
    const boxes = shown.map((body) => ({
      body, y: body.y + 10 * scale,
      halfWidth: Math.max(body.radius, body.label.length * 3.3 * scale) + 7,
      halfHeight: body.radius + 11 * scale + 3,
    }));
    boxes.forEach((a, index) => {
      for (const b of boxes.slice(index + 1)) {
        const [dx, dy] = [b.body.x - a.body.x, b.y - a.y];
        const [overX, overY] = [a.halfWidth + b.halfWidth - Math.abs(dx), a.halfHeight + b.halfHeight - Math.abs(dy)];
        if (overX <= 0 || overY <= 0) continue;
        const axis = overX < overY ? 'vx' : 'vy';
        const push = Math.min(overX, overY) * 0.35 * ((axis === 'vx' ? dx : dy) < 0 ? -1 : 1);
        a.body[axis] = (a.body[axis] ?? 0) - push;
        b.body[axis] = (b.body[axis] ?? 0) + push;
      }
    });
  }

  const attraction = forceLink<Body, Pair>([]).id((body) => body.id).distance(narrow ? 120 : 230).strength(0.12);
  const simulation: Simulation<Body, Pair> = forceSimulation<Body>([])
    .force('charge', forceManyBody<Body>().strength(narrow ? -520 : -900).distanceMax(700))
    .force('collide', forceCollide<Body>((body) => body.radius + (narrow ? 24 : 52)))
    .force('x', forceX<Body>(0).strength((body) => body.type === 'contract' ? 0.2 : narrow ? 0.16 : 0.045))
    .force('y', forceY<Body>(0).strength((body) => body.type === 'contract' ? 0.2 : narrow ? 0.05 : 0.07))
    .force('link', attraction)
    .force('labels', separateLabels)
    .on('tick', place)
    .stop();

  const zooming = zoom<SVGSVGElement, unknown>().scaleExtent([0.2, 4])
    // One finger keeps scrolling the page. Two fingers zoom and pan the graph.
    .filter((event) => event.type.startsWith('touch') ? event.touches.length > 1 : !event.button)
    .on('zoom', ({ transform }) => {
      // Labels grow when zoomed out, so a fitted graph stays readable on a small screen.
      viewport.attr('transform', transform.toString()).style('--label', Math.min(2.4, Math.max(1, 1 / transform.k)));
    });
  svg.call(zooming).on('dblclick.zoom', null).on('click', () => onSelect(''));

  const dragging = drag<SVGGElement, Body>()
    .on('start', (event) => { if (!event.active) simulation.alphaTarget(0.12).restart(); })
    .on('drag', (event, body) => { body.fx = event.x; body.fy = event.y; })
    .on('end', (event) => { if (!event.active) simulation.alphaTarget(0); });

  function place() {
    const paths = new Map(links.map((link) => {
      const [from, to] = [bodies.get(link.source)!, bodies.get(link.target)!];
      return [link.id, curve(from, to, from.radius + 2, to.radius + 2 + arrowLength(Math.round(link.width)), link.offset)];
    }));
    edgeLayer.selectAll<SVGGElement, GraphLink>('.net-edge').selectAll<SVGPathElement, GraphLink>('path')
      .attr('d', (link) => paths.get(link.id)!.path);
    labelLayer.selectAll<SVGTextElement, GraphLink>('text')
      .attr('x', (link) => paths.get(link.id)!.middle.x).attr('y', (link) => paths.get(link.id)!.middle.y);
    nodeLayer.selectAll<SVGGElement, Body>('.net-node').attr('transform', ({ x, y }) => `translate(${x},${y})`);
  }

  function settle() {
    simulation.alpha(1).stop().tick(SETTLE_TICKS);
    place();
  }

  function seed(node: GraphNode, index: number, total: number): Body {
    const link = links.find(({ source, target }) =>
      (source === node.id && bodies.has(target)) || (target === node.id && bodies.has(source)));
    const anchor = link && bodies.get(link.source === node.id ? link.target : link.source);
    const angle = 2 * Math.PI * index / Math.max(1, total);
    const distance = node.type === 'contract' ? 0 : anchor ? 120 : narrow ? 150 : 230;
    return { ...node, x: (anchor?.x ?? 0) + distance * Math.cos(angle), y: (anchor?.y ?? 0) + distance * Math.sin(angle) };
  }

  function update(nodes: GraphNode[], nextLinks: GraphLink[]) {
    links = nextLinks;
    const first = bodies.size === 0;
    let discovered = false;
    shown = nodes.map((node, index) => {
      let body = bodies.get(node.id);
      if (!body) {
        body = seed(node, index, nodes.length);
        bodies.set(node.id, body);
        discovered = true;
      }
      return Object.assign(body, node);
    });
    simulation.nodes(shown);
    const pairs = new Map(links.map(({ source, target }) => [[source, target].sort().join('|'), { source, target }]));
    attraction.links([...pairs.values()]);

    const edges = edgeLayer.selectAll<SVGGElement, GraphLink>('.net-edge').data(links, ({ id }) => id)
      .join((enter) => {
        const group = enter.append('g').attr('data-edge', ({ id }) => id);
        group.append('title');
        group.append('path').attr('class', 'net-hit');
        group.append('path').attr('class', 'net-line');
        return group.on('click', (event, { id }) => { event.stopPropagation(); onSelect(id); });
      })
      .attr('class', ({ risk, operation }) => `net-edge risk-${risk} op-${operation}`);
    edges.select('title').text(({ description }) => description);
    edges.select('.net-hit');
    edges.select('.net-line').attr('stroke-width', ({ width: size }) => size)
      .attr('marker-end', ({ risk, width: size }) => `url(#arrow-${risk}-${Math.round(size)})`);

    labelLayer.selectAll<SVGTextElement, GraphLink>('text').data(links.filter(({ label }) => label), ({ id }) => id)
      .join('text').attr('class', 'net-edge-label').text(({ label }) => narrow ? label.slice(label.lastIndexOf('×')) : label);

    const groups = nodeLayer.selectAll<SVGGElement, Body>('.net-node').data(shown, ({ id }) => id)
      .join((enter) => {
        const group = enter.append('g').attr('data-node', ({ id }) => id).attr('role', 'button').attr('tabindex', 0);
        group.append('title');
        group.append(({ type }) => document.createElementNS('http://www.w3.org/2000/svg', type === 'contract' ? 'rect' : 'circle'))
          .attr('class', 'net-shape');
        group.append('text').attr('class', 'net-count').attr('dy', '.35em');
        group.append('text').attr('class', 'net-label');
        return group.call(dragging)
          .on('click', (event, { id }) => { event.stopPropagation(); onSelect(id); })
          .on('keydown', (event: KeyboardEvent, { id }) => {
            if (event.key !== 'Enter' && event.key !== ' ') return;
            event.preventDefault();
            onSelect(id);
          });
      })
      .attr('class', ({ type }) => `net-node node-${type}`)
      .attr('aria-label', ({ type, name, count }) => `${type === 'contract' ? 'Contract' : 'Wallet'} ${name}, ${count} matching operations`);
    groups.select('title').text(({ id }) => id);
    groups.select('circle').attr('r', ({ radius }) => radius);
    groups.select('rect').attr('rx', 8).attr('x', ({ radius }) => -radius).attr('y', ({ radius }) => -radius)
      .attr('width', ({ radius }) => 2 * radius).attr('height', ({ radius }) => 2 * radius);
    groups.select('.net-count').text(({ count }) => count);
    groups.select('.net-label').attr('y', ({ radius }) => radius + 6).attr('dy', '.8em').text(({ label }) => label);

    // Changed scores, new edges and filters only repaint. New wallets move the layout.
    if (first || (discovered && reduced.matches)) settle();
    else if (discovered) simulation.alpha(0.35).restart();
    place();
    if (!fitted && shown.length) { fit(false); fitted = true; }
  }

  function highlight(selected: string, focus: boolean, related: Set<string>) {
    const active = Boolean(selected) && related.size > 0;
    const isNode = bodies.has(selected);
    const linked = (link: GraphLink) => related.has(link.id);
    const near = new Set(links.filter(linked).flatMap(({ source, target }) => [source, target]));
    edgeLayer.selectAll<SVGGElement, GraphLink>('.net-edge')
      .classed('is-selected', (link) => active && !isNode && linked(link))
      .classed('is-dim', (link) => active && focus && !linked(link));
    labelLayer.selectAll<SVGTextElement, GraphLink>('text').classed('is-dim', (link) => active && focus && !linked(link));
    nodeLayer.selectAll<SVGGElement, Body>('.net-node')
      .classed('is-selected', ({ id }) => id === selected)
      .attr('aria-pressed', ({ id }) => id === selected)
      .classed('is-dim', ({ id }) => active && focus && id !== selected && !near.has(id));
  }

  function pulse(eventIds: string[], stamp: number) {
    if (stamp === pulsed) return;
    pulsed = stamp;
    const added = new Set(eventIds);
    const edges = edgeLayer.selectAll<SVGGElement, GraphLink>('.net-edge').classed('is-new', false);
    void svgElement.getBoundingClientRect(); // Restart the CSS animation on a repeated update.
    edges.classed('is-new', ({ events }) => events.some((id) => added.has(id)));
  }

  function fit(animate = true) {
    if (!shown.length || !width || !height) return;
    const side = narrow ? 58 : 46; // Room for labels, which are larger on small screens.
    const left = Math.min(...shown.map(({ x, radius }) => x - radius - side));
    const right = Math.max(...shown.map(({ x, radius }) => x + radius + side));
    const top = Math.min(...shown.map(({ y, radius }) => y - radius - 40));
    const bottom = Math.max(...shown.map(({ y, radius }) => y + radius + 48));
    const scale = Math.min(1.5, Math.max(0.2, Math.min(width / (right - left), (height - CONTROLS) / (bottom - top))));
    const target = zoomIdentity.translate(width / 2, (height + CONTROLS) / 2).scale(scale).translate(-(left + right) / 2, -(top + bottom) / 2);
    if (animate && !reduced.matches) svg.transition().duration(300).call(zooming.transform, target);
    else svg.call(zooming.transform, target);
  }

  const observer = new ResizeObserver(([entry]) => {
    const { width: nextWidth, height: nextHeight } = entry.contentRect;
    if (Math.abs(nextWidth - width) < 1 && Math.abs(nextHeight - height) < 1) return;
    width = nextWidth;
    height = nextHeight;
    zooming.extent([[0, 0], [width, height]]);
    fit(false);
  });
  observer.observe(svgElement);

  return {
    update, highlight, pulse, fit,
    zoomBy: (factor: number) => { svg.transition().duration(reduced.matches ? 0 : 200).call(zooming.scaleBy, factor); },
    reset() {
      const kept = [...shown];
      bodies.clear();
      kept.forEach((node, index) => {
        const { x, y } = seed(node, index, kept.length);
        bodies.set(node.id, Object.assign(node, { x, y, vx: 0, vy: 0, fx: null, fy: null }));
      });
      settle();
      fit();
    },
    destroy() {
      observer.disconnect();
      simulation.stop();
      svg.interrupt().on('.zoom', null).on('click', null).selectAll('*').remove();
    },
  };
}
