import { describe, it, expect } from 'vitest';
import { computeTreeLayout, computeCircleLayout, computeGridLayout } from '../algorithms';
import { nextFreePosition, boundsOf } from '../placement';
import { scopeLayoutEdges } from '../scope';
import type { TopologyData } from '@/types/topology';

const box = (id: string) => ({ id, width: 100, height: 50 });

describe('layout algorithms', () => {
  it('tree layout centres a parent over its children and keeps input order', () => {
    const pos = computeTreeLayout([box('r'), box('a'), box('b')], [{ source: 'r', target: 'a' }, { source: 'r', target: 'b' }]);
    const r = pos.get('r')!, a = pos.get('a')!, b = pos.get('b')!;
    expect(a.y).toBeGreaterThan(r.y);
    expect(a.x).toBeLessThan(b.x);
    expect(r.x + 50).toBeCloseTo((a.x + b.x + 100) / 2, 5);
  });

  it('tree layout tolerates cycles', () => {
    const pos = computeTreeLayout([box('a'), box('b')], [{ source: 'a', target: 'b' }, { source: 'b', target: 'a' }]);
    expect(pos.size).toBe(2);
  });

  it('circle layout places all nodes without overlap of positions', () => {
    const nodes = ['a', 'b', 'c', 'd', 'e'].map(box);
    const pos = computeCircleLayout(nodes);
    expect(new Set([...pos.values()].map((p) => `${p.x.toFixed(0)},${p.y.toFixed(0)}`)).size).toBe(5);
  });

  it('circle layout keeps large boxes apart, whatever their sizes', () => {
    const sizes: Record<string, [number, number]> = { hub: [440, 330], wide: [900, 290], tall: [300, 600], a: [280, 250], b: [440, 330] };
    const nodes = Object.entries(sizes).map(([id, [width, height]]) => ({ id, width, height }));
    const pos = computeCircleLayout(nodes, ['wide', 'tall', 'a', 'b'].map((t) => ({ source: 'hub', target: t })));
    for (const [i, a] of nodes.entries()) for (const b of nodes.slice(i + 1)) {
      const [p, q] = [pos.get(a.id)!, pos.get(b.id)!];
      expect(p.x < q.x + b.width && q.x < p.x + a.width && p.y < q.y + b.height && q.y < p.y + a.height, `${a.id} on ${b.id}`).toBe(false);
    }
  });

  it('grid layout is row-major', () => {
    const pos = computeGridLayout(['a', 'b', 'c', 'd'].map(box));
    expect(pos.get('a')!.y).toBe(pos.get('b')!.y);
    expect(pos.get('c')!.y).toBeGreaterThan(pos.get('a')!.y);
  });
});

describe('placement', () => {
  it('nextFreePosition avoids occupied rects', () => {
    const size = { width: 100, height: 50 };
    const first = nextFreePosition([], size);
    const occupied = [{ ...first, ...size }];
    const second = nextFreePosition(occupied, size);
    expect(second).not.toEqual(first);
    expect(second.x >= first.x + size.width || second.y >= first.y + size.height).toBe(true);
  });

  it('boundsOf spans all rects', () => {
    const b = boundsOf([{ x: 0, y: 0, width: 10, height: 10 }, { x: 40, y: 20, width: 10, height: 5 }])!;
    expect(b).toEqual({ x: 0, y: 0, width: 50, height: 25 });
  });
});

describe('scope layout edges', () => {
  it('counts interface legs as edges between the subnets they bridge', () => {
    const topology = {
      sites: [{
        id: 's', name: 'S', location: '', position: { x: 0, y: 0 }, subnetConnections: [],
        subnets: [
          { id: 'it', name: 'IT', cidr: '10.0.5.0/24', connections: [], containers: [
            { id: 'fw', name: 'fw', type: 'firewall', ip: '10.0.5.1', interfaces: [{ subnetId: 'ot', ip: '10.0.3.1' }] },
            { id: 'hist', name: 'hist', type: 'workstation', ip: '10.0.5.20', interfaces: [{ subnetId: 'ot', ip: '10.0.3.20' }] },
          ] },
          { id: 'ot', name: 'OT', cidr: '10.0.3.0/24', connections: [], containers: [] },
        ],
      }],
      siteConnections: [],
    } as TopologyData;
    // Two legs between the same pair of subnets give one layout edge.
    expect(scopeLayoutEdges(topology, { level: 'site', siteId: 's' })).toEqual([{ source: 'it', target: 'ot' }]);
    expect(scopeLayoutEdges(topology, { level: 'root' })).toEqual([]);
  });
});
