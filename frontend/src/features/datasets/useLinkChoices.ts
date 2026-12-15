import { useMemo } from 'react';
import type { TopologyData } from '@/types/topology';
import { useDeployedInterfaces } from '@/features/deployment/useDeployedInterfaces';

export interface LinkChoice { id: string; from: string; to: string }

/** The links a capture point can name: the deployed lab's, else the topology's device links. */
export function useLinkChoices(topology: TopologyData): LinkChoice[] {
  const deployed = useDeployedInterfaces();
  return useMemo(() => {
    if (deployed) {
      return deployed.links
        .filter((l) => l.connection_id)
        .map((l) => ({
          id: l.connection_id as string,
          from: String(l.endpoints[0]?.node ?? l.from ?? ''),
          to: String(l.endpoints[1]?.node ?? l.to ?? ''),
        }));
    }
    return topology.sites.flatMap((site) =>
      site.subnets.flatMap((sub) => sub.connections.filter((c) => !!c.id).map((c) => ({ id: c.id as string, from: c.from, to: c.to }))),
    );
  }, [deployed, topology]);
}
