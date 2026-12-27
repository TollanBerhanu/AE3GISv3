import { describe, expect, it, vi } from 'vitest';
import { render } from '@testing-library/react';
import { TooltipProvider } from '@/ui';
import type { TrafficDir } from '@/store';
import type { Line } from '../edges/geometry';
import { shifted } from '../edges/routing';
import { TopologyEdge } from '../edges/TopologyEdge';

// Two 100×40 cards on one row: the link runs left to right at y = 20, from x = 100 to 300.
vi.mock('@xyflow/react', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@xyflow/react')>()),
  useInternalNode: (id: string) => ({ width: 100, height: 40, internals: { positionAbsolute: { x: id === 'a' ? 0 : 300, y: 0 } } }),
}));

function lines(traffic?: TrafficDir, variant = 'link') {
  const props = { id: 'c1', source: 'a', target: 'b', data: { variant, kind: 'container', connectionId: 'c1', active: true, traffic } } as never;
  const { container } = render(<TooltipProvider><svg><TopologyEdge {...props as object as Parameters<typeof TopologyEdge>[0]} /></svg></TooltipProvider>);
  return [...container.querySelectorAll('.react-flow__edge-path')].map((p) => ({
    path: p.getAttribute('d'), moving: p.classList.contains('edge-traffic'), back: p.classList.contains('edge-traffic-rev'),
  }));
}

describe('a link on the canvas', () => {
  it('is one line, moving the way its traffic flows', () => {
    const path = 'M100,20 L300,20';
    expect(lines()).toEqual([{ path, moving: false, back: false }]);
    expect(lines('fwd')).toEqual([{ path, moving: true, back: false }]);
    expect(lines('rev')).toEqual([{ path, moving: true, back: true }]);
  });

  it('is two lines side by side, moving opposite ways, when traffic flows both ways', () => {
    expect(lines('both')).toEqual([
      { path: 'M100,22 L300,22', moving: true, back: false },
      { path: 'M100,18 L300,18', moving: true, back: true },
    ]);
  });

  it('keeps clear of what it crosses when it leaves its subnet', () => {
    const [clear, ...rest] = lines('fwd', 'wan');
    expect(clear).toEqual({ path: 'M100,20 L300,20', moving: false, back: false });
    expect(rest).toHaveLength(1);
  });

  it('keeps the two lines apart at any angle', () => {
    const line: Line = [{ x: 0, y: 0 }, { x: 30, y: 40 }];
    const [a, b] = [shifted(line, 2), shifted(line, -2)];
    expect(Math.hypot(a[0].x - b[0].x, a[0].y - b[0].y)).toBeCloseTo(4);
    expect(Math.hypot(a[1].x - a[0].x, a[1].y - a[0].y)).toBeCloseTo(50);
    expect(shifted([{ x: 5, y: 5 }, { x: 5, y: 5 }], 2).every((p) => Number.isFinite(p.x) && Number.isFinite(p.y))).toBe(true);
  });
});
