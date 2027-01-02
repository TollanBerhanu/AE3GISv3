import { describe, expect, it } from 'vitest';
import type { TopologyData } from '@/types/topology';
import { areLinked } from '../topology';

const t = {
  siteConnections: [{ id: 'x', from: 's1', to: 's2', fromContainer: 'r1', toContainer: 'r2' }],
  sites: [{ id: 's1', subnetConnections: [{ id: 'y', from: 'n1', to: 'n2' }], subnets: [{ id: 'n1', containers: [], connections: [{ id: 'z', from: 'h1', to: 'sw' }] }] }],
} as unknown as TopologyData;

describe('areLinked', () => {
  it.each([['h1', 'sw'], ['sw', 'h1'], ['n2', 'n1'], ['s1', 's2'], ['r2', 'r1']])('%s and %s are', (a, b) => expect(areLinked(t, a, b)).toBe(true));
  it('others are not', () => expect(areLinked(t, 'h1', 'r1')).toBe(false));
});
