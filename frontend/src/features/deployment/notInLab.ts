import type { Connection, TopologyData } from '@/types/topology';
import { nodesOf } from '@/features/monitor/selection';

/** What the design has and the running lab doesn't, or the other way round. `running`: the
 *  lab's devices; `linked`: the connections it was deployed with (null: not known). */
export function notInLab(topology: TopologyData, running: Set<string>, linked: Set<string> | null) {
  const nodes = nodesOf(topology);
  const ids = new Set(nodes.map((n) => n.id));
  const links: Connection[] = topology.sites.flatMap((s) => [...s.subnets.flatMap((n) => n.connections), ...s.subnetConnections]).concat(topology.siteConnections);
  // One that ends at a subnet or a site is between its routers, which the deploy picks.
  const between = (c: Connection) => [c.fromContainer ?? c.from, c.toContainer ?? c.to].every((id) => !!id && running.has(id) && ids.has(id));
  return {
    added: nodes.filter((n) => !running.has(n.id)),
    links: linked ? links.filter((c) => c.id && !linked.has(c.id) && between(c)).length : 0,
    removed: [...running].filter((id) => !ids.has(id)).length,
  };
}
