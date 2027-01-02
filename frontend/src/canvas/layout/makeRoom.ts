import type { Position } from '@/types/topology';
import { toStoredPosition, type CanvasNode } from '../projection';

/** What stays between a box that grew and what it pushed away, unless they were closer before. */
const KEEP_GAP = 64;

/** Where the neighbours of whatever grew between two projections go, so that nothing ends
 *  up under it: everything below it moves down together and everything beside it right, so
 *  rows and columns stay as they are. Only as far as needed: opened a second time, nothing
 *  moves. A group around it may grow again by these moves: ask until there are none. */
export function makeRoom(before: readonly CanvasNode[], after: CanvasNode[]): { id: string; position: Position }[] {
  const was = new Map(before.map((n) => [n.id, n]));
  const at = new Map(after.map((n) => [n.id, { ...n.position }]));
  const pos = (n: CanvasNode) => at.get(n.id)!;
  for (const grown of after) {
    const old = was.get(grown.id);
    if (!old) continue;
    const [oldW, oldH] = [old.width ?? 0, old.height ?? 0];
    const [newW, newH] = [grown.width ?? 0, grown.height ?? 0];
    if (newW <= oldW && newH <= oldH) continue;
    const g = pos(grown);
    const others = after.filter((n) => n.id !== grown.id && n.parentId === grown.parentId);
    const below = others.filter((n) => pos(n).y >= g.y + oldH - 1);
    const beside = others.filter((n) => !below.includes(n) && pos(n).x >= g.x + oldW - 1);
    /** How far those in its way have to move along one axis. */
    const needed = (nodes: CanvasNode[], axis: 'x' | 'y', oldEnd: number, newEnd: number, inTheWay: (n: CanvasNode) => boolean) =>
      Math.max(0, ...nodes.filter(inTheWay).map((n) => newEnd + Math.min(KEEP_GAP, pos(n)[axis] - oldEnd) - pos(n)[axis]));
    const down = needed(below, 'y', g.y + oldH, g.y + newH, (n) => pos(n).x < g.x + newW && pos(n).x + (n.width ?? 0) > g.x);
    const right = needed(beside, 'x', g.x + oldW, g.x + newW, (n) => pos(n).y < g.y + newH && pos(n).y + (n.height ?? 0) > g.y);
    for (const n of below) pos(n).y += down;
    for (const n of beside) pos(n).x += right;
  }
  return after.flatMap((n) => {
    const p = pos(n);
    return p.x === n.position.x && p.y === n.position.y ? [] : [{ id: n.id, position: toStoredPosition({ position: p, parentId: n.parentId }, after) }];
  });
}
