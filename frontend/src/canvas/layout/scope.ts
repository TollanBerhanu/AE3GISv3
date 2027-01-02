// Layout of the direct children of a scope, using the topology's own
// connections as edges. Pure: returns positions, never mutates.
import type { Connection, Position, TopologyData } from '@/types/topology';
import { rankFor } from '@/catalog/catalog';
import { findSite, findSubnet, gatewayOf, type Scope } from '@/lib/topology';
import { LAYOUT_SPACING, NODE_SIZE, type NodeKind } from '../constants';
import { computeLayout, type LayoutEdge, type LayoutMode, type LayoutNode } from './algorithms';
import { boundsOf, groupSize, type Rect } from './placement';
import { layoutPurdue } from './purdue';

export interface ScopeChild {
  id: string;
  kind: NodeKind;
  position?: Position;
}

/** Direct children of a scope with their node kind. */
export function scopeChildren(topology: TopologyData, scope: Scope): ScopeChild[] {
  if (scope.level === 'root') return topology.sites.map((s) => ({ id: s.id, kind: 'site', position: s.position }));
  if (scope.level === 'site') {
    return findSite(topology, scope.siteId)?.subnets.map((s) => ({ id: s.id, kind: 'subnet', position: s.position })) ?? [];
  }
  return findSubnet(topology, scope.siteId, scope.subnetId)?.containers.map((c) => ({ id: c.id, kind: 'device', position: c.position })) ?? [];
}

/** Connections whose endpoints are children of the scope. */
export function scopeConnections(topology: TopologyData, scope: Scope): Connection[] {
  if (scope.level === 'root') return topology.siteConnections;
  if (scope.level === 'site') return findSite(topology, scope.siteId)?.subnetConnections ?? [];
  return findSubnet(topology, scope.siteId, scope.subnetId)?.connections ?? [];
}

/** Interface legs as edges between the scope's children: subnet → subnet at
 *  site scope, site → site at root, so zones a device bridges sit together. */
function legLayoutEdges(topology: TopologyData, scope: Scope): LayoutEdge[] {
  if (scope.level === 'subnet') return [];
  const siteOf = new Map(topology.sites.flatMap((s) => s.subnets.map((n) => [n.id, s.id] as const)));
  const seen = new Set<string>();
  const out: LayoutEdge[] = [];
  for (const site of topology.sites) {
    if (scope.level === 'site' && site.id !== scope.siteId) continue;
    for (const subnet of site.subnets) {
      for (const c of subnet.containers) {
        for (const leg of c.interfaces ?? []) {
          const source = scope.level === 'site' ? subnet.id : site.id;
          const target = scope.level === 'site' ? leg.subnetId : siteOf.get(leg.subnetId);
          if (!target || source === target || (scope.level === 'site' && siteOf.get(target) !== site.id)) continue;
          const key = [source, target].sort().join('|');
          if (seen.has(key)) continue;
          seen.add(key);
          out.push({ source, target });
        }
      }
    }
  }
  return out;
}

/** Edges oriented for a layered layout (router → switch → hosts in a LAN). */
export function scopeLayoutEdges(topology: TopologyData, scope: Scope): LayoutEdge[] {
  const conns = scopeConnections(topology, scope);
  if (scope.level !== 'subnet') return [...conns.map((c) => ({ source: c.from, target: c.to })), ...legLayoutEdges(topology, scope)];
  const subnet = findSubnet(topology, scope.siteId, scope.subnetId);
  const rank = new Map(subnet?.containers.map((c) => [c.id, rankFor(c.type)]) ?? []);
  return conns.map((c) => {
    const fr = rank.get(c.from) ?? 2;
    const tr = rank.get(c.to) ?? 2;
    return fr <= tr ? { source: c.from, target: c.to } : { source: c.to, target: c.from };
  });
}

export interface LayoutScopeOptions {
  /** Rendered sizes to use instead of the default per-kind size (e.g. expanded groups). */
  sizes?: ReadonlyMap<string, { width: number; height: number }>;
  /** Ids drawn expanded (Purdue sizes expanded subnets from their re-laid-out devices). */
  expanded?: Readonly<Record<string, true>>;
  /** Also arrange what is drawn inside the expanded children, innermost first. */
  inside?: boolean;
}

/** Compute positions for every child of a scope with the given algorithm.
 *  Purdue at site scope also places the devices inside every subnet; at root
 *  scope (sites have no level) it falls back to Tree. */
export function layoutScope(topology: TopologyData, scope: Scope, mode: LayoutMode, options: LayoutScopeOptions = {}): Map<string, Position> {
  const children = scopeChildren(topology, scope);
  const edges = scopeLayoutEdges(topology, scope);
  if (mode === 'purdue' && scope.level !== 'root') return layoutPurdue(topology, scope, { expanded: options.expanded, edges });
  const inner = new Map<string, Position>();
  const sizes = new Map(options.sizes);
  for (const child of options.inside ? children : []) {
    if (!options.expanded?.[child.id] || child.kind === 'device') continue;
    const childScope: Scope = scope.level === 'root'
      ? { level: 'site', siteId: child.id }
      : { level: 'subnet', siteId: (scope as { siteId: string }).siteId, subnetId: child.id };
    const placed = layoutScope(topology, childScope, mode, { expanded: options.expanded, inside: true });
    for (const [id, p] of placed) inner.set(id, p);
    const size = groupSizeAt(topology, childScope, placed, options.expanded);
    if (size) sizes.set(child.id, size);
  }
  const nodes: LayoutNode[] = children.map((c) => ({ id: c.id, ...(sizes.get(c.id) ?? NODE_SIZE[c.kind]) }));

  let priority: Map<string, number> | undefined;
  if (scope.level === 'subnet') {
    const subnet = findSubnet(topology, scope.siteId, scope.subnetId);
    priority = new Map(subnet?.containers.map((c) => [c.id, rankFor(c.type)]) ?? []);
  }

  const spacing = scope.level === 'root' ? { ...LAYOUT_SPACING.root, direction: 'LR' as const } : LAYOUT_SPACING[scope.level];

  // In a LAN the gateway router is the natural root; make sure it is first so
  // the tree pass places it top-centre.
  if (scope.level === 'subnet') {
    const subnet = findSubnet(topology, scope.siteId, scope.subnetId);
    const gw = subnet ? gatewayOf(subnet) : undefined;
    if (gw) {
      const i = nodes.findIndex((n) => n.id === gw.id);
      if (i > 0) nodes.unshift(...nodes.splice(i, 1));
    }
  }

  return new Map([...inner, ...computeLayout(mode, nodes, edges, { ...spacing, priority })]);
}

/** How large an expanded group is drawn once its children are where `placed` puts them. */
function groupSizeAt(
  topology: TopologyData, scope: Scope, placed: ReadonlyMap<string, Position>, expanded: Readonly<Record<string, true>>,
): { width: number; height: number } | undefined {
  const rects = scopeChildren(topology, scope).map((c): Rect => {
    const size = scope.level === 'site' && expanded[c.id]
      ? groupSizeAt(topology, { level: 'subnet', siteId: scope.siteId, subnetId: c.id }, placed, expanded)
      : undefined;
    return { ...(placed.get(c.id) ?? c.position ?? { x: 0, y: 0 }), ...(size ?? NODE_SIZE[c.kind]) };
  });
  const bounds = boundsOf(rects);
  return bounds && groupSize(bounds);
}
