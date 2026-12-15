import { beforeAll, describe, expect, it } from 'vitest';
import { applyCatalog } from '@/catalog/catalog';
import { CATALOG } from '@/test/catalogFixture';
import type { TopologyData } from '@/types/topology';
import {
  addSelection, completeGroup, devicesOf, emptyMembers, filterSummary, fromCapture, groupMembers, groupPoints, linksOf, namesOf, newGroup,
  parsePort, targetDevices, type Group, type Link,
} from '../groups';
import { complete, groupMarks } from '../model';

// Office (r1, sw1, h1-h3, fs) and Servers (r2, sw2, web, db; the ids has a leg
// in Office), routers joined by a subnet connection. Mirrors the backend's
// tests/test_datasets_groups.py.
const c = (id: string, type: string, ip = '', extra: object = {}) => ({ id, name: id.toUpperCase(), type, ip, ...extra });
const topology = {
  sites: [
    {
      id: 'hq',
      name: 'HQ',
      subnets: [
        {
          id: 'office',
          name: 'Office',
          cidr: '10.1.0.0/24',
          containers: [c('r1', 'router', '10.1.0.1'), c('sw1', 'switch'), c('h1', 'workstation', '10.1.0.10'), c('h2', 'workstation', '10.1.0.11'), c('h3', 'workstation', '10.1.0.12'), c('fs', 'file-server', '10.1.0.20')],
          connections: [
            { id: 'c-h1', from: 'h1', to: 'sw1' },
            { id: 'c-h2', from: 'h2', to: 'sw1' },
            { id: 'c-h3', from: 'h3', to: 'sw1' },
            { id: 'c-fs', from: 'fs', to: 'sw1' },
            { id: 'c-r1', from: 'sw1', to: 'r1' },
          ],
        },
        {
          id: 'servers',
          name: 'Servers',
          cidr: '10.2.0.0/24',
          purdueLevel: 3,
          containers: [c('r2', 'router', '10.2.0.1'), c('sw2', 'switch'), c('web', 'web-server', '10.2.0.10'), c('db', 'database-server', '10.2.0.20'), c('ids', 'ids', '10.2.0.30', { interfaces: [{ subnetId: 'office', ip: '10.1.0.30' }] })],
          connections: [
            { id: 'c-web', from: 'web', to: 'sw2' },
            { id: 'c-db', from: 'db', to: 'sw2' },
            { id: 'c-r2', from: 'r2', to: 'sw2' },
          ],
        },
      ],
      subnetConnections: [{ id: 'c-core', from: 'office', to: 'servers' }],
    },
  ],
  siteConnections: [],
} as unknown as TopologyData;

let devices: ReturnType<typeof devicesOf>;
let links: Link[];
beforeAll(() => {
  applyCatalog(CATALOG);
  devices = devicesOf(topology);
  links = linksOf(topology, null);
});

const group = (members: Partial<Group['members']>, listen: Group['listen'] = 'devices') => ({ ...newGroup('G', members), listen });
const members = (m: Partial<Group['members']>) => groupMembers(group(m), devices, topology);
const points = (g: Group) => groupPoints(g, groupMembers(g, devices, topology), links, devices).map((p) => p.node);

describe('a group\'s members', () => {
  it('are a union, then narrowed, then excluded', () => {
    expect(members({ subnets: ['office'] })).toEqual(['r1', 'sw1', 'h1', 'h2', 'h3', 'fs', 'ids']); // a leg counts
    expect(members({ subnets: ['office'], only_types: ['workstation'] })).toEqual(['h1', 'h2', 'h3']);
    expect(members({ subnets: ['office'], only_types: ['workstation'], exclude: ['h2'] })).toEqual(['h1', 'h3']);
    expect(members({ nodes: ['db'], types: ['web-server'] })).toEqual(['web', 'db']);
    expect(members({ sites: ['hq'] })).toHaveLength(11);
    expect(members({})).toEqual([]);
  });

  it('can be picked by Purdue level', () => {
    // The servers subnet is level 3: its devices without a level of their own.
    const l3 = members({ purdue_levels: [3] });
    expect(l3).toContain('r2');
    expect(l3).not.toContain('h1');
  });
});

describe('a group\'s capture points', () => {
  it('cover every link a member is on once, at a host before its switch', () => {
    expect(points(group({ subnets: ['office'] }))).toEqual(['h1', 'h2', 'h3', 'fs', 'r1', 'r1']);
  });

  it('at the edge are only the links leaving the group', () => {
    expect(points(group({ subnets: ['office'] }, 'edge'))).toEqual(['r1']);
    expect(points(group({ subnets: ['office'], only_types: ['workstation'] }, 'edge'))).toEqual(['h1', 'h2', 'h3']);
  });

  it('include hand-picked links whatever the members', () => {
    expect(points(group({ nodes: ['web'], links: ['c-core'] }))).toEqual(['web', 'r1']);
  });
});

describe('a canvas selection', () => {
  it('adds devices, subnet and site cards, and links', () => {
    const m = { ...emptyMembers(), exclude: ['h1'] };
    const added = addSelection(m, { nodeIds: ['h1', 'servers', 'hq', 'nope'], edgeIds: ['c-core', 'x'] }, topology, new Set(['c-core']));
    expect(added).toBe(4);
    expect(m).toMatchObject({ nodes: ['h1'], subnets: ['servers'], sites: ['hq'], links: ['c-core'], exclude: [] });
    expect(addSelection(m, { nodeIds: ['h1'], edgeIds: [] }, topology, new Set())).toBe(0);
  });
});

describe('reading and storing groups', () => {
  it('turn older capture points into groups, one per filter', () => {
    const groups = fromCapture([
      { id: 'a', target: { kind: 'node', node_id: 'h1' }, filter: '', headers_only: false },
      { id: 'b', target: { kind: 'link', connection_id: 'c-core', endpoint: null }, filter: '', headers_only: false },
      { id: 'c', target: { kind: 'node', node_id: 'db' }, filter: 'tcp', headers_only: true },
    ]);
    expect(groups.map((g) => [g.id, g.name, g.members.nodes, g.members.links, g.filter.raw, g.headers_only])).toEqual([
      ['capture', 'Capture points', ['h1'], ['c-core'], '', false],
      ['capture-2', 'Capture points 2', ['db'], [], 'tcp', true],
    ]);
    const r = complete({ id: 'r', name: 'R', capture: [{ id: 'a', target: { kind: 'node', node_id: 'h1' } }] as never });
    expect(r.capture).toEqual([]);
    expect(r.groups[0].members.nodes).toEqual(['h1']);
  });

  it('fill what a stored group lacks', () => {
    const g = completeGroup({ id: 'g', name: 'G', members: { subnets: ['office'] } as never });
    expect(g).toMatchObject({ listen: 'devices', display_filter: '', headers_only: false, filter: { mode: 'all', protocols: [], direction: 'both' } });
    expect(g.members).toMatchObject({ subnets: ['office'], nodes: [], exclude: [] });
  });

  it('read their filter in a few words', () => {
    const groups = [{ ...newGroup('Servers'), id: 'srv' }];
    const names = namesOf(topology, groups);
    expect(filterSummary({ mode: 'only', protocols: ['tcp', 'modbus'], peers: [{ kind: 'group', id: 'srv' }, { kind: 'subnet', id: 'office' }, { kind: 'node', id: 'h1' }], ports: ['502'], direction: 'in', raw: 'x' }, names)).toBe(
      'TCP, Modbus, port 502 only · with Servers, Office +1 · inbound · custom',
    );
    expect(filterSummary({ mode: 'all', protocols: ['tcp'], peers: [], ports: [], direction: 'both', raw: '' }, names)).toBe('');
  });

  it('mark the open group\'s members for the canvas', () => {
    const g = { ...newGroup('Office', { subnets: ['office'], only_types: ['workstation'] }), id: 'o' };
    const withRecipe = { ...topology, datasets: [{ ...complete({ id: 'r', name: 'R' }), groups: [g] }] } as TopologyData;
    const marks = groupMarks(withRecipe, 'r', 'o')!;
    expect([...marks.nodes.keys()]).toEqual(['h1', 'h2', 'h3']);
    expect(marks.nodes.get('h1')).toEqual({ color: 'var(--chart-1)', label: 'Office' });
    // The links it captures on, in its colour (each member's own link).
    expect([...marks.links.values()].every((c) => c === 'var(--chart-1)')).toBe(true);
    expect(marks.links.size).toBeGreaterThan(0);
    expect(groupMarks(withRecipe, 'r', 'nope')).toBeUndefined();
  });
});

describe('activity targets', () => {
  it('are devices, groups\' members and subnets\' hosts (as the backend resolves them)', () => {
    const devices = devicesOf(topology);
    const groups = [{ ...newGroup('Office', { subnets: ['office'], only_types: ['workstation'] }), id: 'o' }];
    const of = (t: Parameters<typeof targetDevices>[0]) => targetDevices(t, groups, devices, topology);
    expect(of({ groups: ['o'] })).toEqual(['h1', 'h2', 'h3']);
    // A subnet's hosts, a leg counting; not its router or switch.
    expect(of({ subnets: ['office'] })).toEqual(['h1', 'h2', 'h3', 'fs', 'ids']);
    expect(of({ nodes: ['web', 'r1'] })).toEqual(['r1', 'web']); // named: any role, topology order
    expect(of(undefined)).toEqual([]);
  });

  it('read a typed port or range, refusing anything else', () => {
    expect(parsePort('8443')).toBe('8443');
    expect(parsePort(' 8000 - 8100 ')).toBe('8000-8100');
    expect(parsePort('99999')).toBeNull();
    expect(parsePort('90-80')).toBeNull();
    expect(parsePort('http')).toBeNull();
  });
});
