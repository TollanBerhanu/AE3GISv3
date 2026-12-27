import type { InternalNode } from '@xyflow/react';
import type { Position } from '@/types/topology';
import type { Rect } from '../layout/placement';

function boxOf(node: InternalNode): Rect {
  const { x, y } = node.internals.positionAbsolute;
  const width = node.measured?.width ?? node.width ?? 0;
  const height = node.measured?.height ?? node.height ?? 0;
  return { x, y, width, height };
}

export function center(b: Rect): Position {
  return { x: b.x + b.width / 2, y: b.y + b.height / 2 };
}

/** Point where the ray from `b`'s centre toward `toward` exits `b`'s rectangle. */
export function exitPoint(b: Rect, toward: Position): Position {
  const c = center(b);
  const dx = toward.x - c.x;
  const dy = toward.y - c.y;
  if (dx === 0 && dy === 0) return c;
  const hw = b.width / 2;
  const hh = b.height / 2;
  const tx = dx !== 0 ? hw / Math.abs(dx) : Infinity;
  const ty = dy !== 0 ? hh / Math.abs(dy) : Infinity;
  const t = Math.min(tx, ty);
  return { x: c.x + dx * t, y: c.y + dy * t };
}

/** The plain straight link: from border to border, along the line between the centres. */
export function floatingLine(source: InternalNode, target: InternalNode): [Position, Position] {
  const sb = boxOf(source);
  const tb = boxOf(target);
  return [exitPoint(sb, center(tb)), exitPoint(tb, center(sb))];
}
