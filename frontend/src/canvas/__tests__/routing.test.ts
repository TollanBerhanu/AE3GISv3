import { describe, expect, it } from 'vitest';
import type { CanvasEdge, CanvasNode } from '../projection';
import { pathOf, routed, shifted } from '../edges/routing';
import { labelScale } from '../useZoomLevel';

const W = 188, H = 60;
const card = (id: string, x: number, y: number, parentId?: string) => ({ id, type: 'device', position: { x, y }, width: W, height: H, parentId, data: { kind: 'device' } }) as unknown as CanvasNode;
const group = (id: string, x: number, y: number) => ({ id, type: 'group', position: { x, y }, width: 440, height: 330, data: { kind: 'group' } }) as unknown as CanvasNode;
const link = (id: string, source: string, target: string, variant = 'wan', label?: string) => ({ id, source, target, data: { variant, kind: 'subnet', connectionId: id, active: true, label } }) as unknown as CanvasEdge;

type P = { x: number; y: number };
const inside = (p: P, x: number, y: number) => p.x > x && p.x < x + W && p.y > y && p.y < y + H;
/** Points every few pixels along the line. */
const walk = (line: P[]) => line.slice(1).flatMap((b, i) => {
  const a = line[i];
  const n = Math.max(1, Math.ceil(Math.hypot(b.x - a.x, b.y - a.y) / 4));
  return Array.from({ length: n + 1 }, (_, k) => ({ x: a.x + ((b.x - a.x) * k) / n, y: a.y + ((b.y - a.y) * k) / n }));
});

// Three expanded subnets under each other, as the Tree layout puts them: the
// routers on top, a switch and three devices in one column line below.
const spots: Record<string, [number, number]> = {};
const nodes: CanvasNode[] = [];
['a', 'b', 'c'].forEach((s, i) => {
  nodes.push(group(s, 0, i * 400));
  for (const [name, x, y] of [['r', 224, 60], ['sw', 224, 190], ['h1', 24, 320], ['h2', 224, 320], ['h3', 424, 320]] as const) {
    nodes.push(card(`${s}-${name}`, x, y, s));
    spots[`${s}-${name}`] = [x, y + i * 400];
  }
});
const inner = ['a', 'b', 'c'].flatMap((s) => [link(`${s}1`, `${s}-sw`, `${s}-r`, 'uplink'), link(`${s}2`, `${s}-sw`, `${s}-h2`, 'link')]);

describe('links between expanded subnets', () => {
  const out = routed(nodes, [...inner, link('ab', 'a-r', 'b-r'), link('bc', 'b-r', 'c-r', 'wan', 'WAN 40 ms')]);
  const by = new Map(out.map((e) => [e.id, e.data!]));

  it('go round the cards between their routers', () => {
    for (const id of ['ab', 'bc']) {
      const route = by.get(id)!.route!;
      expect(route.length).toBeGreaterThan(2);
      for (const p of walk(route)) for (const [x, y] of Object.values(spots)) expect(inside(p, x, y)).toBe(false);
    }
  });

  it('never run along each other or a link inside a subnet', () => {
    const upright = (id: string) => by.get(id)!.route!.slice(1).map((p, i) => [by.get(id)!.route![i], p]).filter(([a, b]) => a.x === b.x);
    for (const [a] of [...upright('ab'), ...upright('bc')]) expect(Math.abs(a.x - (224 + W / 2))).toBeGreaterThan(8);
    for (const [a, b] of upright('ab')) for (const [c, d] of upright('bc')) {
      const shared = Math.min(Math.max(a.y, b.y), Math.max(c.y, d.y)) - Math.max(Math.min(a.y, b.y), Math.min(c.y, d.y));
      expect(shared > 1 && Math.abs(a.x - c.x) < 11).toBe(false);
    }
  });

  it('keep their label off every card', () => {
    const { x, y } = by.get('bc')!.labelAt!;
    for (const [cx, cy] of Object.values(spots)) expect(x + 37 > cx && x - 37 < cx + W && y + 10 > cy && y - 10 < cy + H).toBe(false);
  });

  it('leave the links inside a subnet as they are', () => {
    for (const e of inner) expect(out).toContain(e);
  });
});

describe('links with nothing in the way', () => {
  const row = [card('x', 0, 0), card('y', 400, 0), card('z', 800, 0)];

  it('stay straight, and the list stays the same one', () => {
    const edges = [link('1', 'x', 'y'), link('2', 'y', 'z')];
    expect(routed(row, edges)).toBe(edges);
  });

  it('go round a card on the same row', () => {
    const [e] = routed(row, [link('1', 'x', 'z')]);
    for (const p of walk(e.data!.route!)) expect(inside(p, 400, 0)).toBe(false);
  });

  it('run side by side when they join the same two cards, whichever way they were drawn', () => {
    const ys = routed(row, [link('1', 'x', 'y'), link('2', 'y', 'x'), link('3', 'x', 'y')]).map((e) => e.data!.route![0].y).sort((a, b) => a - b);
    expect(ys).toEqual([18, 30, 42]);
  });

  it('rather go a little further than across other links', () => {
    // A router over its switch over two devices, and the link down to the next subnet.
    const cards = [card('r', 100, 0), card('sw', 100, 130), card('l', 0, 260), card('h', 228, 260), card('next', 100, 500)];
    const inner = [link('1', 'sw', 'r', 'uplink'), link('2', 'sw', 'l', 'link'), link('3', 'sw', 'h', 'link')];
    const route = routed(cards, [...inner, link('4', 'r', 'next')]).find((e) => e.id === '4')!.data!.route!;
    const beside = walk(route).filter((p) => p.y > 260 && p.y < 320).every((p) => p.x < 0 || p.x > 228 + W);
    expect(beside).toBe(true);
  });

  it('stay straight when there is no way round', () => {
    const walls = [card('s', 0, 0), card('t', 0, 400), ...Array.from({ length: 21 }, (_, i) => card(`w${i}`, (i - 10) * W, 200))];
    const edges = [link('1', 's', 't')];
    const [e] = routed(walls, edges);
    expect(e.data!.route === undefined || walk(e.data!.route).every((p) => !inside(p, 0, 200))).toBe(true);
  });
});

it('draws corners round and keeps the two lanes of a bent link apart', () => {
  const line = [{ x: 0, y: 0 }, { x: 40, y: 0 }, { x: 40, y: 100 }];
  expect(pathOf(line)).toBe('M0,0 L32,0 Q40,0 40,8 L40,100');
  expect(shifted(line, 2)).toEqual([{ x: 0, y: 2 }, { x: 38, y: 2 }, { x: 38, y: 100 }]);
});

it('is quick on a big lab', () => {
  const many: CanvasNode[] = [];
  const edges: CanvasEdge[] = [];
  for (let s = 0; s < 20; s++) {
    for (let h = 0; h < 25; h++) many.push(card(`${s}-${h}`, (h % 5) * 200, s * 500 + Math.floor(h / 5) * 80));
    if (s) edges.push(link(`l${s}`, '0-2', `${s}-2`));
  }
  const start = performance.now();
  routed(many, edges);
  expect(performance.now() - start).toBeLessThan(400);
});

it('makes room for the larger labels of a zoomed-out map', () => {
  const [e] = routed(nodes, [link('bc', 'b-r', 'c-r', 'wan', 'WAN 40 ms')], labelScale(0.45));
  const { x, y } = e.data!.labelAt!;
  for (const [cx, cy] of Object.values(spots)) expect(x + 70 > cx && x - 70 < cx + W && y + 19 > cy && y - 19 < cy + H).toBe(false);
  expect([labelScale(2), labelScale(1), labelScale(0.45), labelScale(0.1)]).toEqual([1, 1, 2, 2.5]);
});
