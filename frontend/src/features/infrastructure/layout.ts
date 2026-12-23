/** Fixed positions and orthogonal connection paths. No force simulation, so nothing moves by itself. */
export interface Point { x: number; y: number }
export interface Place extends Point { width: number; height: number }
type Side = 'left' | 'right' | 'top' | 'bottom';
/** Side and offset along it at both ends, with the corners in between. */
export type Route = [from: Side, fromOffset: number, corners: [number, number][], to: Side, toOffset: number];
export interface Layout {
  name: 'wide' | 'narrow'; width: number; height: number;
  places: Record<string, Place>; groups: { id: string; x: number; y: number; width: number; height: number; bottom?: boolean }[]; routes: Record<string, Route>;
  /** Label positions from the center of the source, where the middle of the line would lie on a card. */
  labels: Record<string, [number, number]>;
}

const place = (x: number, y: number, width: number, height: number): Place => ({ x, y, width, height });

export const wide: Layout = {
  name: 'wide', width: 1256, height: 676, labels: {},
  places: {
    sentinel: place(92, 112, 152, 54), dashboard: place(92, 200, 152, 54), api: place(286, 156, 152, 54), 'simulation-runner': place(286, 372, 152, 54),
    anvil: place(474, 156, 172, 168), AuditRegistry: place(474, 146, 140, 32), DeFiPlatform: place(474, 200, 140, 32),
    kafka: place(906, 158, 632, 124),
    'transactions.onchain': place(668, 184, 142, 32), 'transactions.offchain': place(822, 184, 142, 32),
    'transactions.enriched': place(976, 184, 142, 32), 'alerts.critical': place(1130, 184, 142, 32),
    collector: place(474, 372, 152, 54), 'session-producer': place(640, 372, 152, 54), enricher: place(806, 372, 152, 54),
    'ml-worker': place(972, 372, 152, 54), 'audit-worker': place(1138, 372, 152, 54),
    'session-files': place(412, 500, 132, 44), postgres: place(846, 585, 740, 56), 'evidence-files': place(130, 630, 132, 44),
  },
  groups: [
    { id: 'APPLICATION', x: 6, y: 44, width: 364, height: 384 }, { id: 'BLOCKCHAIN', x: 380, y: 44, width: 188, height: 204 },
    { id: 'STREAMING', x: 582, y: 44, width: 648, height: 184 }, { id: 'INGESTION', x: 390, y: 336, width: 334, height: 92, bottom: true },
    { id: 'PROCESSING', x: 728, y: 336, width: 162, height: 92, bottom: true }, { id: 'MACHINE_LEARNING', x: 894, y: 336, width: 162, height: 92, bottom: true },
    { id: 'AUDIT', x: 1060, y: 336, width: 162, height: 92, bottom: true }, { id: 'PERSISTENCE', x: 6, y: 448, width: 1226, height: 220 },
  ],
  routes: {
    'sentinel>api': ['right', 0, [[189, 112], [189, 147]], 'left', -9],
    'dashboard>api': ['right', 0, [[189, 200], [189, 165]], 'left', 9],
    'api>anvil': ['right', 0, [], 'left', 0],
    'api>postgres': ['bottom', -20, [[266, 282], [198, 282], [198, 594]], 'left', 9],
    'evidence-files>api': ['top', 54, [[184, 258], [246, 258]], 'bottom', -40],
    'simulation-runner>DeFiPlatform': ['right', 0, [[375, 372], [375, 200]], 'left', 0],
    'simulation-runner>session-files': ['bottom', 40, [[326, 500]], 'left', 0],
    'simulation-runner>postgres': ['bottom', -10, [[276, 576]], 'left', -9],
    'DeFiPlatform>collector': ['bottom', 0, [], 'top', 0],
    'collector>transactions.onchain': ['top', 45, [[519, 306], [650, 306]], 'bottom', -18],
    'collector>postgres': ['bottom', 45, [], 'top', -327],
    'session-files>session-producer': ['right', 0, [[600, 500]], 'bottom', -40],
    'session-producer>transactions.offchain': ['top', 25, [[665, 288], [808, 288]], 'bottom', -14],
    'session-producer>postgres': ['bottom', 45, [], 'top', -161],
    'transactions.onchain>enricher': ['bottom', 18, [[686, 264], [770, 264]], 'top', -36],
    'transactions.offchain>enricher': ['bottom', 14, [], 'top', 30],
    'enricher>transactions.enriched': ['top', 55, [[861, 296], [958, 296]], 'bottom', -18],
    'enricher>postgres': ['bottom', 45, [], 'top', 5],
    'transactions.enriched>ml-worker': ['bottom', 14, [], 'top', 18],
    'ml-worker>alerts.critical': ['top', 50, [[1022, 296], [1112, 296]], 'bottom', -18],
    'ml-worker>postgres': ['bottom', 45, [], 'top', 171],
    'alerts.critical>audit-worker': ['bottom', 16, [], 'top', 8],
    'audit-worker>AuditRegistry': ['right', -10, [[1244, 362], [1244, 22], [575, 22], [575, 146]], 'right', 0],
    'audit-worker>evidence-files': ['right', 10, [[1226, 382], [1226, 640]], 'right', 10],
    'audit-worker>postgres': ['bottom', 62, [], 'top', 354],
  },
};

export const narrow: Layout = {
  name: 'narrow', width: 460, height: 1030,
  labels: {
    ...Object.fromEntries(['simulation-runner', 'collector', 'session-producer', 'enricher', 'ml-worker', 'audit-worker'].map((id) => [`${id}>postgres`, [-36, 44]])),
    'audit-worker>evidence-files': [-40, 142], 'evidence-files>api': [190, 0], 'api>postgres': [50, 46],
  },
  places: {
    sentinel: place(100, 40, 150, 52), dashboard: place(100, 122, 150, 52), api: place(345, 81, 150, 52), 'simulation-runner': place(100, 240, 150, 52),
    'session-files': place(100, 345, 132, 42),
    anvil: place(340, 250, 180, 150), AuditRegistry: place(340, 246, 140, 32), DeFiPlatform: place(340, 294, 140, 32),
    collector: place(100, 452, 150, 52), 'session-producer': place(100, 546, 150, 52), enricher: place(100, 640, 150, 52),
    'ml-worker': place(100, 734, 150, 52), 'audit-worker': place(100, 828, 150, 52),
    kafka: place(340, 636, 180, 430),
    'transactions.onchain': place(340, 500, 146, 34), 'transactions.offchain': place(340, 582, 146, 34),
    'transactions.enriched': place(340, 690, 146, 34), 'alerts.critical': place(340, 790, 146, 34),
    postgres: place(228, 918, 400, 50), 'evidence-files': place(100, 1000, 132, 42),
  },
  groups: [],
  routes: {
    'sentinel>api': ['right', 0, [[222, 40], [222, 73]], 'left', -8],
    'dashboard>api': ['right', 0, [[222, 122], [222, 89]], 'left', 8],
    'api>anvil': ['bottom', 0, [], 'top', 5],
    'api>postgres': ['right', 8, [[442, 89], [442, 918]], 'right', 0],
    'evidence-files>api': ['right', 0, [[454, 1000], [454, 73]], 'right', -8],
    'simulation-runner>DeFiPlatform': ['right', 0, [[196, 240], [196, 294]], 'left', 0],
    'simulation-runner>session-files': ['bottom', 0, [], 'top', 0],
    'simulation-runner>postgres': ['left', 0, [[10, 240], [10, 912]], 'left', -6],
    'DeFiPlatform>collector': ['bottom', -20, [[320, 402], [130, 402]], 'top', 30],
    'collector>transactions.onchain': ['right', 0, [[232, 452], [232, 493]], 'left', -7],
    'collector>postgres': ['left', 0, [[10, 452], [10, 912]], 'left', -6],
    'session-files>session-producer': ['right', 0, [[188, 345], [188, 538]], 'right', -8],
    'session-producer>transactions.offchain': ['right', 8, [[232, 554], [232, 575]], 'left', -7],
    'session-producer>postgres': ['left', 0, [[10, 546], [10, 912]], 'left', -6],
    'transactions.onchain>enricher': ['left', 7, [[218, 507], [218, 624]], 'right', -16],
    'transactions.offchain>enricher': ['left', 7, [[232, 589], [232, 636]], 'right', -4],
    'enricher>transactions.enriched': ['right', 12, [[232, 652], [232, 683]], 'left', -7],
    'enricher>postgres': ['left', 0, [[10, 640], [10, 912]], 'left', -6],
    'transactions.enriched>ml-worker': ['left', 7, [[232, 697], [232, 726]], 'right', -8],
    'ml-worker>alerts.critical': ['right', 8, [[232, 742], [232, 783]], 'left', -7],
    'ml-worker>postgres': ['left', 0, [[10, 734], [10, 912]], 'left', -6],
    'alerts.critical>audit-worker': ['left', 7, [[232, 797], [232, 820]], 'right', -8],
    'audit-worker>AuditRegistry': ['right', 8, [[206, 836], [206, 246]], 'left', 0],
    'audit-worker>evidence-files': ['bottom', -60, [[40, 880], [18, 880], [18, 1000]], 'left', 0],
    'audit-worker>postgres': ['left', 0, [[10, 828], [10, 912]], 'left', -6],
  },
};

function anchor(at: Place, side: Side, offset: number): Point {
  if (side === 'left' || side === 'right') return { x: at.x + (side === 'left' ? -1 : 1) * at.width / 2, y: at.y + offset };
  return { x: at.x + offset, y: at.y + (side === 'top' ? -1 : 1) * at.height / 2 };
}
const horizontal = (side: Side) => side === 'left' || side === 'right';

/** The corners of a connection. Next to a moved node they follow it, so the lines stay orthogonal. */
export function route(places: Record<string, Place>, source: string, target: string, [from, a, corners, to, b]: Route): Point[] {
  const [start, end] = [anchor(places[source], from, a), anchor(places[target], to, b)];
  let middle = corners.map(([x, y]) => ({ x, y }));
  if (!middle.length && start.x !== end.x && start.y !== end.y) {
    middle = horizontal(from)
      ? [{ x: (start.x + end.x) / 2, y: 0 }, { x: (start.x + end.x) / 2, y: 0 }]
      : [{ x: 0, y: (start.y + end.y) / 2 }, { x: 0, y: (start.y + end.y) / 2 }];
  }
  if (middle.length) {
    if (horizontal(from)) middle[0].y = start.y; else middle[0].x = start.x;
    const last = middle[middle.length - 1];
    if (horizontal(to)) last.y = end.y; else last.x = end.x;
  }
  return [start, ...middle, end];
}

/** SVG path with rounded corners. */
export function roundedPath(points: Point[], radius = 9) {
  const step = (from: Point, to: Point, size: number) => {
    const length = Math.hypot(to.x - from.x, to.y - from.y) || 1;
    const part = Math.min(size, length / 2) / length;
    return `${+(from.x + (to.x - from.x) * part).toFixed(1)},${+(from.y + (to.y - from.y) * part).toFixed(1)}`;
  };
  return points.map((point, index) => {
    if (!index) return `M${+point.x.toFixed(1)},${+point.y.toFixed(1)}`;
    if (index === points.length - 1) return `L${+point.x.toFixed(1)},${+point.y.toFixed(1)}`;
    return `L${step(point, points[index - 1], radius)}Q${+point.x.toFixed(1)},${+point.y.toFixed(1)} ${step(point, points[index + 1], radius)}`;
  }).join('');
}

/** Middle of the longest segment, where a label has the most room. */
export function labelPoint(points: Point[]): Point {
  let best = { x: points[0].x, y: points[0].y, size: -1 };
  points.slice(1).forEach((end, index) => {
    const start = points[index];
    const size = Math.hypot(end.x - start.x, end.y - start.y);
    if (size > best.size) best = { x: (start.x + end.x) / 2, y: (start.y + end.y) / 2, size };
  });
  return { x: best.x, y: best.y };
}

export const LABEL_HEIGHT = 14;
/** Moves labels down until none covers another, and keeps them inside the drawing. */
export function spreadLabels(labels: (Point & { id: string; width: number })[], total: number): Map<string, Point> {
  const placed: { left: number; right: number; y: number }[] = [];
  const result = new Map<string, Point>();
  for (const { id, x: wanted, y: start, width } of [...labels].sort((a, b) => a.y - b.y || a.x - b.x)) {
    const x = Math.min(total - width / 2 - 4, Math.max(width / 2 + 4, wanted));
    let y = start - 4;
    const [left, right] = [x - width / 2 - 3, x + width / 2 + 3];
    const covers = () => placed.find((other) => left < other.right && right > other.left && Math.abs(other.y - y) < LABEL_HEIGHT);
    for (let other = covers(); other; other = covers()) y = other.y + LABEL_HEIGHT;
    placed.push({ left, right, y });
    result.set(id, { x, y });
  }
  return result;
}
