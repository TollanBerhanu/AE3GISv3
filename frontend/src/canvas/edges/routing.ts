// Where links run and where their labels sit (pure). A link is always a straight
// line between its two cards; it passes under any card on the way. One that would
// lie on top of another link is moved sideways until both can be seen: otherwise
// traffic on one would look like traffic on the other. Links inside one subnet
// never move, the ones between subnets and sites make room.
import type { Position } from '@/types/topology';
import type { Rect } from '../layout/placement';
import type { CanvasEdge, CanvasNode } from '../projection';
import { center, exitPoint, type Line } from './geometry';

/** Between two links side by side: room for two lanes of traffic on each. */
const APART = 12;
/** How far aside a link may move, nearest first; past that it stays where it is. */
const ASIDE = [0, 1, -1, 2, -2, 3, -3].map((n) => n * APART);
/** Links this close in direction (about 5°) for this long lie on each other. */
const SAME_WAY = 0.09;
const SHARED = 16;
const LABEL_HEIGHT = 20;
const LABEL_CHAR = 6.5;
const LABEL_PADDING = 16;
/** Along the link, from its middle outwards. */
const LABEL_SPOTS = [0.5, 0.45, 0.55, 0.4, 0.6, 0.35, 0.65, 0.3, 0.7, 0.25, 0.75, 0.2, 0.8, 0.15, 0.85, 0.1, 0.9];

/** The cards as drawn, in canvas coordinates; the frames around expanded sites
 *  and subnets are not cards. */
function cardsOf(nodes: readonly CanvasNode[]): Map<string, Rect> {
  const byId = new Map(nodes.map((n) => [n.id, n]));
  const out = new Map<string, Rect>();
  for (const n of nodes) {
    if (n.type === 'group') continue;
    let { x, y } = n.position;
    for (let p = n.parentId ? byId.get(n.parentId) : undefined; p; p = p.parentId ? byId.get(p.parentId) : undefined) {
      x += p.position.x;
      y += p.position.y;
    }
    out.set(n.id, { x, y, width: n.width ?? 0, height: n.height ?? 0 });
  }
  return out;
}

/** Whether two lines run along each other, closer than `APART`, for a stretch. */
function together([a, b]: Line, [c, d]: Line): boolean {
  const l = Math.hypot(b.x - a.x, b.y - a.y), m = Math.hypot(d.x - c.x, d.y - c.y);
  if (!l || !m) return false;
  const u = { x: (b.x - a.x) / l, y: (b.y - a.y) / l };
  if (Math.abs(u.x * (d.y - c.y) - u.y * (d.x - c.x)) / m > SAME_WAY) return false;
  // Seen from the first line: how far along it, and how far beside it.
  const along = (p: Position) => (p.x - a.x) * u.x + (p.y - a.y) * u.y;
  const beside = (p: Position) => (p.y - a.y) * u.x - (p.x - a.x) * u.y;
  const [p, q] = along(c) < along(d) ? [c, d] : [d, c];
  const from = Math.max(0, along(p)), to = Math.min(l, along(q));
  if (to - from < SHARED) return false;
  const at = (t: number) => beside(p) + ((beside(q) - beside(p)) * (t - along(p))) / (along(q) - along(p));
  const [s, e] = [at(from), at(to)];
  return s * e < 0 || Math.min(Math.abs(s), Math.abs(e)) < APART - 1;
}

/** The line moved `by` to the right of the way it runs (down, on a line drawn
 *  left to right): traffic keeps right, so each way has a lane of its own. */
export function shifted([a, b]: Line, by: number): Line {
  const l = Math.hypot(b.x - a.x, b.y - a.y);
  if (!l || !by) return [a, b];
  const dx = (-(b.y - a.y) / l) * by, dy = ((b.x - a.x) / l) * by;
  return [{ x: a.x + dx, y: a.y + dy }, { x: b.x + dx, y: b.y + dy }];
}

/** From border to border between two cards, `by` beside the line through their
 *  middles; null when that misses one of them. */
function between(s: Rect, t: Rect, by: number): Line | null {
  const [a, b] = shifted([center(s), center(t)], by);
  const on = (r: Rect, p: Position) => p.x > r.x && p.x < r.x + r.width && p.y > r.y && p.y < r.y + r.height;
  return on(s, a) && on(t, b) ? [exitPoint(s, b, a), exitPoint(t, a, b)] : null;
}

/** The point `at` (0–1) of the way along a line. */
export const pointAlong = ([a, b]: Line, at: number): Position => ({ x: a.x + (b.x - a.x) * at, y: a.y + (b.y - a.y) * at });

/** Where on the line its label covers no card and no other label, as near its
 *  middle as can be; its middle when there is no such place. */
function labelSpot(line: Line, text: string, scale: number, cards: readonly Rect[], labels: readonly Rect[]): Rect {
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

export const pathOf = ([a, b]: Line) => `M${a.x},${a.y} L${b.x},${b.y}`;

/** Whether a link stays inside one subnet. */
export const inSubnet = (data: CanvasEdge['data']) => data?.variant === 'link' || data?.variant === 'uplink';

/** The edges with where they run (`route`, when moved aside) and where their
 *  label sits (`labelAt`). Edges that need neither come back as they are, and so
 *  does the list when none does. `labelScale`: how much larger than usual labels
 *  are drawn. */
export function routed(nodes: readonly CanvasNode[], edges: CanvasEdge[], labelScale = 1): CanvasEdge[] {
  if (!edges.some((e) => !inSubnet(e.data) || e.data?.label)) return edges;
  const cards = cardsOf(nodes);
  const all = [...cards.values()];
  const lines = new Map<string, Line>();
  const moving: { id: string; s: Rect; t: Rect; line: Line; length: number }[] = [];
  for (const e of edges) {
    const s = cards.get(e.source), t = cards.get(e.target);
    if (!s || !t) continue;
    const line: Line = [exitPoint(s, center(t)), exitPoint(t, center(s))];
    lines.set(e.id, line);
    if (!inSubnet(e.data)) moving.push({ id: e.id, s, t, line, length: Math.hypot(line[1].x - line[0].x, line[1].y - line[0].y) });
  }
  const aside = new Set(moving.map((m) => m.id));
  const taken = [...lines].flatMap(([id, line]) => (aside.has(id) ? [] : [line]));
  const routes = new Map<string, Line>();
  // Short ones first: the long ones are easier to follow when they are moved.
  for (const m of moving.sort((a, b) => a.length - b.length)) {
    let line = m.line;
    for (const by of ASIDE) {
      const moved = by ? between(m.s, m.t, by) : m.line;
      if (!moved || taken.some((other) => together(moved, other))) continue;
      line = moved;
      if (by) routes.set(m.id, moved);
      break;
    }
    taken.push(line);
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
