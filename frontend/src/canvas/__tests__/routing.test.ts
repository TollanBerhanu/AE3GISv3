import { describe, expect, it } from 'vitest';
import type { CanvasEdge, CanvasNode } from '../projection';
import { routed } from '../edges/routing';
import { labelScale } from '../useZoomLevel';

const W = 188, H = 60;
const card = (id: string, x: number, y: number, parentId?: string) => ({ id, type: 'device', position: { x, y }, width: W, height: H, parentId, data: { kind: 'device' } }) as unknown as CanvasNode;
const group = (id: string, x: number, y: number) => ({ id, type: 'group', position: { x, y }, width: 440, height: 330, data: { kind: 'group' } }) as unknown as CanvasNode;
const link = (id: string, source: string, target: string, variant = 'wan', label?: string) => ({ id, source, target, data: { variant, kind: 'subnet', connectionId: id, active: true, label } }) as unknown as CanvasEdge;

type P = { x: number; y: number };
/** How far `p` lies beside the line. */
const beside = ([a, b]: P[], p: P) => Math.abs((b.x - a.x) * (p.y - a.y) - (b.y - a.y) * (p.x - a.x)) / Math.hypot(b.x - a.x, b.y - a.y);
const middle = (id: string): P => ({ x: spots[id][0] + W / 2, y: spots[id][1] + H / 2 });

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
  const out = routed(nodes, [...inner, link('ab', 'a-r', 'b-r'), link('bc', 'b-r', 'c-r', 'wan', 'WAN 40 ms'), link('ac', 'a-r', 'c-r')]);
  const by = new Map(out.map((e) => [e.id, e.data!]));

  it('stay straight, from card to card, whatever is on the way', () => {
    for (const [id, from, to] of [['ab', 'a-r', 'b-r'], ['bc', 'b-r', 'c-r'], ['ac', 'a-r', 'c-r']]) {
      const [a, b] = by.get(id)!.route!;
      expect([a.x, a.y, b.y]).toEqual([b.x, spots[from][1] + H, spots[to][1]]);
      expect(Math.abs(a.x - middle(from).x)).toBeLessThan(W / 2);
    }
  });

  it('lie beside the links they would cover, and beside each other', () => {
    const xs = [middle('a-r').x, by.get('ab')!.route![0].x, by.get('ac')!.route![0].x].sort((p, q) => p - q);
    expect([xs[1] - xs[0], xs[2] - xs[1]]).toEqual([12, 12]);
    // One after the other, in the same place: nothing to tell apart.
    expect(by.get('bc')!.route![0].x).toBe(by.get('ab')!.route![0].x);
  });

  it('keep their label off every card', () => {
    const { x, y } = by.get('bc')!.labelAt!;
    for (const [cx, cy] of Object.values(spots)) expect(x + 37 > cx && x - 37 < cx + W && y + 10 > cy && y - 10 < cy + H).toBe(false);
  });

  it('leave the links inside a subnet as they are', () => {
    for (const e of inner) expect(out).toContain(e);
  });
});

describe('links with none along them', () => {
  const row = [card('x', 0, 0), card('y', 400, 0), card('z', 800, 0), card('low', 400, 300)];

  it('are left alone, and the list stays the same one', () => {
    const edges = [link('1', 'x', 'y'), link('2', 'y', 'z'), link('3', 'low', 'x')];
    expect(routed(row, edges)).toBe(edges);
    // Crossing is not lying on each other; nor is a card on the way.
    const crossing = [link('1', 'x', 'z'), link('2', 'low', 'y')];
    expect(routed(row, crossing)).toBe(crossing);
  });

  it('move aside for a shorter one on the same row', () => {
    const [short, long] = routed(row, [link('1', 'x', 'y'), link('2', 'x', 'z')]);
    expect(short.data!.route).toBeUndefined();
    expect(long.data!.route).toEqual([{ x: W, y: 42 }, { x: 800, y: 42 }]);
  });

  it('run side by side when they join the same two cards, whichever way they were drawn', () => {
    const ys = routed(row, [link('1', 'x', 'y'), link('2', 'y', 'x'), link('3', 'x', 'y')]).map((e) => e.data!.route?.[0].y ?? 30);
    expect([...ys].sort((a, b) => a - b)).toEqual([18, 30, 42]);
  });

  it('stay where they are when a card has no room for one more', () => {
    const many = routed(row, Array.from({ length: 9 }, (_, i) => link(String(i), 'x', 'y')));
    for (const e of many) for (const p of e.data!.route ?? []) expect(p.y > 0 && p.y < H).toBe(true);
  });

  it('are told apart at any angle', () => {
    const cards = [card('p', 0, 0), card('q', 300, 200), card('r', 600, 400)];
    const [, long] = routed(cards, [link('1', 'p', 'q'), link('2', 'p', 'r')]);
    const straight = [{ x: W / 2, y: H / 2 }, { x: 600 + W / 2, y: 400 + H / 2 }];
    for (const p of long.data!.route!) expect(beside(straight, p)).toBeCloseTo(12);
  });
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
  expect(performance.now() - start).toBeLessThan(200);
});

it('makes room for the larger labels of a zoomed-out map', () => {
  const [e] = routed(nodes, [link('bc', 'b-r', 'c-r', 'wan', 'WAN 40 ms')], labelScale(0.45));
  const { x, y } = e.data!.labelAt!;
  for (const [cx, cy] of Object.values(spots)) expect(x + 70 > cx && x - 70 < cx + W && y + 19 > cy && y - 19 < cy + H).toBe(false);
  expect([labelScale(2), labelScale(1), labelScale(0.45), labelScale(0.1)]).toEqual([1, 1, 2, 2.5]);
});
