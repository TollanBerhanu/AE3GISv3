import { describe, expect, it, vi } from 'vitest';
import { render } from '@testing-library/react';
import { TooltipProvider } from '@/ui';
import type { TrafficDir } from '@/store';
import { lane } from '../edges/geometry';
import { TopologyEdge } from '../edges/TopologyEdge';

// Two 100×40 cards on one row: the link runs left to right at y = 20, from x = 100 to 300.
vi.mock('@xyflow/react', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@xyflow/react')>()),
  useInternalNode: (id: string) => ({ width: 100, height: 40, internals: { positionAbsolute: { x: id === 'a' ? 0 : 300, y: 0 } } }),
}));

function lines(traffic?: TrafficDir) {
  const props = { id: 'c1', source: 'a', target: 'b', data: { variant: 'link', kind: 'container', connectionId: 'c1', active: true, traffic } } as never;
  const { container } = render(<TooltipProvider><svg><TopologyEdge {...props as object as Parameters<typeof TopologyEdge>[0]} /></svg></TooltipProvider>);
  return [...container.querySelectorAll('.react-flow__edge-path')].map((p) => ({
    path: p.getAttribute('d'), moving: p.classList.contains('edge-traffic'), back: p.classList.contains('edge-traffic-rev'),
  }));
}

describe('a link on the canvas', () => {
  it('is one line, moving the way its traffic flows', () => {
    const path = 'M 100,20L 300,20';
    expect(lines()).toEqual([{ path, moving: false, back: false }]);
    expect(lines('fwd')).toEqual([{ path, moving: true, back: false }]);
    expect(lines('rev')).toEqual([{ path, moving: true, back: true }]);
  });

  it('is two lines side by side, moving opposite ways, when traffic flows both ways', () => {
    expect(lines('both')).toEqual([
      { path: 'M 100,22L 300,22', moving: true, back: false },
      { path: 'M 100,18L 300,18', moving: true, back: true },
    ]);
  });

  it('keeps the two lines apart at any angle', () => {
    const line = { sx: 0, sy: 0, tx: 30, ty: 40 };
    const [a, b] = [lane(line, 2), lane(line, -2)];
    expect(Math.hypot(a.sx - b.sx, a.sy - b.sy)).toBeCloseTo(4);
    expect(Math.hypot(a.tx - a.sx, a.ty - a.sy)).toBeCloseTo(50);
    expect(lane({ sx: 5, sy: 5, tx: 5, ty: 5 }, 2)).toEqual({ sx: 5, sy: 5, tx: 5, ty: 5 });
  });
});
