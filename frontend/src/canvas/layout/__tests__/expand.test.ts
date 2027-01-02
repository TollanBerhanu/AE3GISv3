import { beforeEach, describe, expect, it } from 'vitest';
import { useAppStore } from '@/store';
import { project } from '../../projection';
import { expandInPlace } from '../expand';

const S = () => useAppStore.getState();
const look = () => project({ topology: S().topology, scope: { level: 'root' }, expanded: S().expanded }).nodes;

describe('expandInPlace', () => {
  let site: string;
  let subnets: string[];
  beforeEach(() => {
    S().newTopology('Test');
    site = S().addSite({ name: 'Plant' });
    subnets = ['A', 'B'].map((name, i) => S().addSubnet({ siteId: site, name, cidr: `10.0.${i}.0/24` })!);
    for (const id of subnets) for (const n of ['1', '2', '3']) S().addContainer({ subnetId: id, name: n, type: 'workstation' });
    S().collapseAll();
    S().markClean();
  });

  it('shows every device, with nothing on top of anything and nothing to save', () => {
    expandInPlace([site, ...subnets], { level: 'root' });
    const [a, b] = subnets.map((id) => look().find((n) => n.id === id)!);
    expect(look().filter((n) => n.type === 'device')).toHaveLength(10); // each subnet comes with a router and a switch
    const apart = a.position.x + a.width! <= b.position.x || b.position.x + b.width! <= a.position.x
      || a.position.y + a.height! <= b.position.y || b.position.y + b.height! <= a.position.y;
    expect(apart).toBe(true);
    expect(S().dirty).toBe(false);
  });

  it('moves nothing on a canvas that only shows', () => {
    const before = JSON.stringify(S().topology);
    expandInPlace([site, ...subnets], { level: 'root' }, true);
    expect(S().expanded[site]).toBe(true);
    expect(JSON.stringify(S().topology)).toBe(before);
  });
});
