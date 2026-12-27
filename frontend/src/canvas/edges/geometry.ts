import type { InternalNode } from '@xyflow/react';
import type { Position } from '@/types/topology';
import type { Rect } from '../layout/placement';

/** A straight link, from one card's border to the other's. */
export type Line = [Position, Position];

function boxOf(node: InternalNode): Rect {
  const { x, y } = node.internals.positionAbsolute;
  const width = node.measured?.width ?? node.width ?? 0;
  const height = node.measured?.height ?? node.height ?? 0;
  return { x, y, width, height };
}

export function center(b: Rect): Position {
  return { x: b.x + b.width / 2, y: b.y + b.height / 2 };
}

/** Point where the ray from `from` (inside `b`; its centre unless given) toward
 *  `toward` exits `b`'s rectangle. */
export function exitPoint(b: Rect, toward: Position, from = center(b)): Position {
  const dx = toward.x - from.x;
  const dy = toward.y - from.y;
  if (dx === 0 && dy === 0) return from;
  const tx = dx !== 0 ? ((dx > 0 ? b.x + b.width : b.x) - from.x) / dx : Infinity;
  const ty = dy !== 0 ? ((dy > 0 ? b.y + b.height : b.y) - from.y) / dy : Infinity;
  const t = Math.min(tx, ty);
  return { x: from.x + dx * t, y: from.y + dy * t };
}

/** The plain straight link: from border to border, along the line between the centres. */
export function floatingLine(source: InternalNode, target: InternalNode): Line {
  const sb = boxOf(source);
  const tb = boxOf(target);
  return [exitPoint(sb, center(tb)), exitPoint(tb, center(sb))];
}
