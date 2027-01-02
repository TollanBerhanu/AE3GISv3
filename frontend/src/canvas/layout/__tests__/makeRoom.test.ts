import { beforeEach, describe, expect, it } from 'vitest';
import { arrangeQuietly, clearHistory, undo, useAppStore } from '@/store';
import { project, type CanvasNode } from '../../projection';
import { makeRoom } from '../makeRoom';

const box = (id: string, x: number, y: number, width: number, height: number, parentId?: string) =>
  ({ id, type: 'subnet', position: { x, y }, width, height, parentId, data: {} }) as unknown as CanvasNode;
const overlap = (a: CanvasNode, b: CanvasNode) =>
  a.position.x < b.position.x + b.width! && b.position.x < a.position.x + a.width!
  && a.position.y < b.position.y + b.height! && b.position.y < a.position.y + a.height!;

describe('makeRoom', () => {
  it('moves the rows below down and what is beside it right, only as far as needed', () => {
    const rest = [box('below', 0, 200, 200, 100), box('same-row', 900, 200, 200, 100), box('beside', 300, 0, 200, 100), box('above', 0, -300, 200, 100)];
    const moved = makeRoom([box('a', 0, 0, 200, 100), ...rest], [box('a', 0, 0, 500, 400), ...rest]);
    expect(moved).toEqual([
      { id: 'below', position: { x: 0, y: 464 } },
      { id: 'same-row', position: { x: 900, y: 464 } },
      { id: 'beside', position: { x: 564, y: 0 } },
    ]);
  });

  it('opens several at once without one ending up on another', () => {
    const before = [box('a', 0, 0, 200, 100), box('b', 300, 0, 200, 100), box('c', 600, 0, 200, 100)];
    const after = before.map((n) => ({ ...n, width: 500, height: 300 }) as CanvasNode);
    const at = new Map(makeRoom(before, after).map((m) => [m.id, m.position]));
    expect(at.get('b')!.x).toBeGreaterThanOrEqual(500);
    expect(at.get('c')!.x).toBeGreaterThanOrEqual(at.get('b')!.x + 500);
  });

  it('moves nothing when there is room already, something closes or nothing changed', () => {
    const [shut, open, b] = [box('a', 0, 0, 200, 100), box('a', 0, 0, 500, 400), box('b', 0, 464, 200, 100)];
    expect(makeRoom([shut, b], [open, b])).toEqual([]);
    expect(makeRoom([open, b], [shut, b])).toEqual([]);
    expect(makeRoom([open, b], [open, b])).toEqual([]);
  });

  it('only moves neighbours within the same group', () => {
    const rest = [box('site', 0, 0, 600, 400), box('b', 50, 200, 200, 100, 'site'), box('other', 50, 200, 200, 100)];
    const moved = makeRoom([box('a', 50, 50, 200, 100, 'site'), ...rest], [box('a', 50, 50, 200, 250, 'site'), ...rest]);
    expect(moved.map((m) => m.id)).toEqual(['b']);
  });
});

describe('arrangeQuietly', () => {
  const S = () => useAppStore.getState();
  let ids: string[];
  const look = () => project({ topology: S().topology, scope: { level: 'root' }, expanded: S().expanded }).nodes;
  beforeEach(() => {
    S().newTopology('Test');
    ids = ['A', 'B', 'C'].map((name) => S().addSite({ name }));
    for (const siteId of ids) S().addSubnet({ siteId, name: 'LAN', cidr: '10.0.1.0/24' });
    S().moveNodes(ids.map((id, i) => ({ id, position: { x: 0, y: i * 120 } })));
    S().markClean();
    clearHistory();
  });

  it('makes room without leaving an unsaved change or something to undo', () => {
    const before = look();
    S().setExpanded([ids[0]], true);
    const moves = makeRoom(before, look());
    expect(moves.map((m) => m.id)).toEqual([ids[1], ids[2]]);
    arrangeQuietly(() => S().moveNodes(moves));
    const [a, b, c] = ids.map((id) => look().find((n) => n.id === id)!);
    expect([overlap(a, b), overlap(b, c), overlap(a, c)]).toEqual([false, false, false]);
    expect(S().dirty).toBe(false);
    undo();
    expect(S().topology.sites[1].position).toEqual(b.position);
  });

  it('leaves edits that were there unsaved', () => {
    S().updateSite(ids[0], { name: 'A2' });
    arrangeQuietly(() => S().moveNodes([{ id: ids[1], position: { x: 5, y: 5 } }]));
    expect(S().dirty).toBe(true);
  });
});
