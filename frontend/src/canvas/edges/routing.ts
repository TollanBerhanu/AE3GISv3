// Where links run and where their labels sit (pure). A link is a straight line
// between its two cards unless that line would pass behind another card: then
// it would also lie on top of the links there, and traffic on one would look
// like traffic on both. Such a link goes round, in straight pieces. Links inside
// one subnet stay straight: that subnet's layout is made for them.
import type { Position } from '@/types/topology';
import type { Rect } from '../layout/placement';
import type { CanvasEdge, CanvasNode } from '../projection';
import { center, exitPoint } from './geometry';

/** Space kept between a link that goes round and the cards it passes. */
const CLEAR = 8;
/** Between two links side by side. */
const APART = 12;
/** Where a link may leave the side of a card, measured from its middle. */
const PORTS = [0, -APART, APART];
/** A lane is tried again this many steps further out when another link is in it. */
const STEPS = [0, 1, 2, 3];
/** What a corner, and crossing another link, count for in length. */
const CORNER = 30;
const CROSSING = 400;
/** The closest lanes to try; past that a link stays straight. */
const MAX_LANES = 60;
const LABEL_HEIGHT = 20;
const LABEL_CHAR = 6.5;
const LABEL_PADDING = 16;
/** Along the link, from its middle outwards. */
const LABEL_SPOTS = [0.5, 0.45, 0.55, 0.4, 0.6, 0.35, 0.65, 0.3, 0.7, 0.25, 0.75, 0.2, 0.8, 0.15, 0.85, 0.1, 0.9];

type Card = Rect & { id: string };
type Line = Position[];
/** A straight part of one. */
type Piece = [Position, Position];

/** The cards as drawn, in canvas coordinates; the frames around expanded sites
 *  and subnets are not in a link's way. */
export function cardsOf(nodes: readonly CanvasNode[]): Map<string, Card> {
  const byId = new Map(nodes.map((n) => [n.id, n]));
  const out = new Map<string, Card>();
  for (const n of nodes) {
    if (n.type === 'group') continue;
    let { x, y } = n.position;
    for (let p = n.parentId ? byId.get(n.parentId) : undefined; p; p = p.parentId ? byId.get(p.parentId) : undefined) {
      x += p.position.x;
      y += p.position.y;
    }
    out.set(n.id, { id: n.id, x, y, width: n.width ?? 0, height: n.height ?? 0 });
  }
  return out;
}

/** Whether the piece a–b touches `r` grown by `by`. */
function hits(a: Position, b: Position, r: Rect, by: number): boolean {
  const x0 = r.x - by, x1 = r.x + r.width + by, y0 = r.y - by, y1 = r.y + r.height + by;
  let from = 0, to = 1;
  for (const [p, d, lo, hi] of [[a.x, b.x - a.x, x0, x1], [a.y, b.y - a.y, y0, y1]]) {
    if (d === 0) {
      if (p <= lo || p >= hi) return false;
      continue;
    }
    const t0 = (lo - p) / d, t1 = (hi - p) / d;
    from = Math.max(from, Math.min(t0, t1));
    to = Math.min(to, Math.max(t0, t1));
    if (from >= to) return false;
  }
  return true;
}

const pieces = (line: Line): Piece[] => line.slice(1).map((p, i) => [line[i], p]);
const lengthOf = (line: Line) => pieces(line).reduce((sum, [a, b]) => sum + Math.hypot(b.x - a.x, b.y - a.y), 0);

/** Whether two upright (or two level) pieces run side by side, closer than `APART`. */
function together([a, b]: Piece, [c, d]: Piece): boolean {
  const along = (k: 'x' | 'y', o: 'x' | 'y') =>
    Math.abs(a[k] - b[k]) < 1 && Math.abs(c[k] - d[k]) < 1 && Math.abs(a[k] - c[k]) < APART - 1 &&
    Math.min(Math.max(a[o], b[o]), Math.max(c[o], d[o])) - Math.max(Math.min(a[o], b[o]), Math.min(c[o], d[o])) > 1;
  return along('x', 'y') || along('y', 'x');
}

/** Whether two pieces cross (touching at an end is not crossing). */
function cross([a, b]: Piece, [c, d]: Piece): boolean {
  const side = (p: Position, q: Position, r: Position) => (q.x - p.x) * (r.y - p.y) - (q.y - p.y) * (r.x - p.x);
  return side(a, b, c) * side(a, b, d) < 0 && side(c, d, a) * side(c, d, b) < 0;
}

/** Drops points that repeat or lie on the way to the next one. */
function tidy(line: Line): Line {
  const out: Line = [];
  for (const p of line) {
    const [a, b] = [out[out.length - 2], out[out.length - 1]];
    if (b && a && ((a.x === b.x && b.x === p.x) || (a.y === b.y && b.y === p.y))) out.pop();
    const last = out[out.length - 1];
    if (!last || last.x !== p.x || last.y !== p.y) out.push(p);
  }
  return out;
}

const turned = (r: Rect): Rect => ({ x: r.y, y: r.x, width: r.height, height: r.width });
const turnedLine = (line: Line): Line => line.map(({ x, y }) => ({ x: y, y: x }));

/** The ways out of card `c` to an upright lane at `x`: from the side facing it,
 *  or from the top or the bottom and then across. */
function waysOut(c: Rect, x: number): Line[] {
  const m = center(c);
  const out: Line[] = [];
  const side = x >= c.x + c.width + CLEAR ? c.x + c.width : x <= c.x - CLEAR ? c.x : null;
  for (const port of PORTS) {
    if (side !== null && Math.abs(port) < c.height / 2) out.push([{ x: side, y: m.y + port }, { x, y: m.y + port }]);
    if (Math.abs(port) < c.width / 2) {
      const px = m.x + port;
      out.push([{ x: px, y: c.y }, { x: px, y: c.y - APART }, { x, y: c.y - APART }]);
      out.push([{ x: px, y: c.y + c.height }, { x: px, y: c.y + c.height + APART }, { x, y: c.y + c.height + APART }]);
    }
  }
  return out;
}

interface Way { line: Line; cost: number }

/** The best line from `s` to `t` by an upright lane beside one of `cards`, made
 *  of pieces that are `free`: short, with few corners and `crossings`. */
function byUpright(s: Rect, t: Rect, cards: readonly Rect[], free: (p: Piece) => boolean, crossings: (l: Line) => number): Way | null {
  const [a, b] = [center(s).x, center(t).x];
  const detour = (x: number) => Math.abs(x - a) + Math.abs(x - b);
  const lanes = new Set<number>();
  for (const c of [s, t, ...cards]) for (const k of STEPS) {
    lanes.add(c.x + c.width + APART * (k + 1));
    lanes.add(c.x - APART * (k + 1));
  }
  let best: Way | null = null;
  for (const x of [...lanes].sort((p, q) => detour(p) - detour(q) || q - p).slice(0, MAX_LANES)) {
    const open = (c: Rect) => waysOut(c, x).filter((way) => pieces(way).every(free));
    const from = open(s);
    const to = from.length ? open(t) : [];
    for (const f of from) for (const g of to) {
      const line = tidy([...f, ...[...g].reverse()]);
      let cost = lengthOf(line) + (line.length - 2) * CORNER;
      if (best && cost >= best.cost) continue;
      if (!free([f[f.length - 1], g[g.length - 1]])) continue;
      cost += crossings(line) * CROSSING;
      if (!best || cost < best.cost) best = { line, cost };
    }
  }
  return best;
}

/** The best way round `cards` that no other link runs along; null: none was found. */
function wayRound(s: Card, t: Card, cards: readonly Card[], taken: readonly Piece[]): Line | null {
  const others = cards.filter((c) => c.id !== s.id && c.id !== t.id);
  // Its own two cards: it touches them at its ends only.
  const free = ([a, b]: Piece) =>
    !hits(a, b, s, -1) && !hits(a, b, t, -1) && !others.some((c) => hits(a, b, c, CLEAR)) && !taken.some((q) => together([a, b], q));
  const crossings = (line: Line) => pieces(line).reduce((n, p) => n + taken.filter((q) => cross(p, q)).length, 0);
  const upright = byUpright(s, t, others, free, crossings);
  const level = byUpright(turned(s), turned(t), others.map(turned), (p) => free(turnedLine(p) as Piece), (l) => crossings(turnedLine(l)));
  if (level && (!upright || level.cost < upright.cost)) return turnedLine(level.line);
  return upright?.line ?? null;
}

/** The point `at` (0–1) of the way along a line. */
export function pointAlong(line: Line, at: number): Position {
  let left = lengthOf(line) * at;
  for (const [a, b] of pieces(line)) {
    const l = Math.hypot(b.x - a.x, b.y - a.y);
    if (left <= l && l > 0) return { x: a.x + ((b.x - a.x) * left) / l, y: a.y + ((b.y - a.y) * left) / l };
    left -= l;
  }
  return line[line.length - 1];
}

/** Where on the line its label covers no card and no other label, as near its
 *  middle as can be; its middle when there is no such place. */
function labelSpot(line: Line, text: string, scale: number, cards: readonly Card[], labels: readonly Rect[]): Rect {
  const width = (text.length * LABEL_CHAR + LABEL_PADDING) * scale;
  const height = LABEL_HEIGHT * scale;
  const boxes = [...cards, ...labels];
  const boxAt = (at: number): Rect => {
    const p = pointAlong(line, at);
    return { x: p.x - width / 2, y: p.y - height / 2, width, height };
  };
  const free = (r: Rect) => boxes.every((b) => r.x >= b.x + b.width || r.x + r.width <= b.x || r.y >= b.y + b.height || r.y + r.height <= b.y);
  return LABEL_SPOTS.map(boxAt).find(free) ?? boxAt(0.5);
}

/** The line moved `by` to the right of the way it runs, corners included. */
export function shifted(line: Line, by: number): Line {
  if (!by) return line;
  const sides = pieces(line).map(([a, b]) => {
    const l = Math.hypot(b.x - a.x, b.y - a.y) || 1;
    return { x: (-(b.y - a.y) / l) * by, y: ((b.x - a.x) / l) * by };
  });
  return line.map((p, i) => {
    const before = sides[i - 1], after = sides[i];
    // Corners are square, so a corner moves with both of its pieces.
    const d = before && after ? { x: before.x + after.x, y: before.y + after.y } : (before ?? after);
    return { x: p.x + d.x, y: p.y + d.y };
  });
}

/** An SVG path along the line, its corners rounded. */
export function pathOf(line: Line, radius = 8): string {
  const parts = [`M${line[0].x},${line[0].y}`];
  for (let i = 1; i < line.length - 1; i++) {
    const [a, p, b] = [line[i - 1], line[i], line[i + 1]];
    const [la, lb] = [Math.hypot(a.x - p.x, a.y - p.y), Math.hypot(b.x - p.x, b.y - p.y)];
    const r = Math.min(radius, la / 2, lb / 2);
    parts.push(`L${p.x + ((a.x - p.x) / la) * r},${p.y + ((a.y - p.y) / la) * r}`, `Q${p.x},${p.y} ${p.x + ((b.x - p.x) / lb) * r},${p.y + ((b.y - p.y) / lb) * r}`);
  }
  const end = line[line.length - 1];
  parts.push(`L${end.x},${end.y}`);
  return parts.join(' ');
}

const inSubnet = (e: CanvasEdge) => e.data?.variant === 'link' || e.data?.variant === 'uplink';

/** The edges with where they run (`route`, unless it is the plain straight
 *  line) and where their label sits (`labelAt`). Edges that need neither come
 *  back as they are, and so does the list when none does. `labelScale`: how much
 *  larger than usual labels are drawn. */
export function routed(nodes: readonly CanvasNode[], edges: CanvasEdge[], labelScale = 1): CanvasEdge[] {
  if (!edges.some((e) => !inSubnet(e) || e.data?.label)) return edges;
  const cards = cardsOf(nodes);
  const all = [...cards.values()];
  const straight = (e: CanvasEdge): Line | null => {
    const s = cards.get(e.source), t = cards.get(e.target);
    return s && t ? [exitPoint(s, center(t)), exitPoint(t, center(s))] : null;
  };
  const lines = new Map<string, Line>();
  const round: CanvasEdge[] = [];
  const pairs = new Map<string, CanvasEdge[]>();
  for (const e of edges) {
    const line = straight(e);
    if (!line) continue;
    lines.set(e.id, line);
    if (inSubnet(e)) continue;
    if (all.some((c) => c.id !== e.source && c.id !== e.target && hits(line[0], line[1], c, 0))) round.push(e);
    else {
      const key = [e.source, e.target].sort().join(' ');
      pairs.set(key, [...(pairs.get(key) ?? []), e]);
    }
  }
  const routes = new Map<string, Line>();
  // Several links between the same two cards: side by side.
  for (const same of pairs.values()) {
    if (same.length < 2) continue;
    same.forEach((e, i) => {
      const by = (i - (same.length - 1) / 2) * APART;
      routes.set(e.id, shifted(lines.get(e.id)!, e.source === same[0].source ? by : -by));
    });
  }
  const gone = new Set(round.map((e) => e.id));
  const taken = edges.flatMap((e) => (gone.has(e.id) || !lines.has(e.id) ? [] : pieces(routes.get(e.id) ?? lines.get(e.id)!)));
  // Short ones first: they have the least room to move.
  for (const e of [...round].sort((a, b) => lengthOf(lines.get(a.id)!) - lengthOf(lines.get(b.id)!))) {
    const way = wayRound(cards.get(e.source)!, cards.get(e.target)!, all, taken);
    if (way) routes.set(e.id, way);
    taken.push(...pieces(way ?? lines.get(e.id)!));
  }
  const labels: Rect[] = [];
  let changed = false;
  const out = edges.map((e) => {
    const line = routes.get(e.id) ?? lines.get(e.id);
    if (!line || (!routes.has(e.id) && !e.data?.label)) return e;
    changed = true;
    let labelAt: Position | undefined;
    if (e.data?.label) {
      const box = labelSpot(line, e.data.label, labelScale, all, labels);
      labels.push(box);
      labelAt = center(box);
    }
    return { ...e, data: { ...e.data!, route: routes.get(e.id), labelAt } };
  });
  return changed ? out : edges;
}
