// Capture groups (pure): who is in a group, where it captures, and how its
// filter reads. Mirrors the backend (domain/datasets/groups.py) so the panel's
// counts and the canvas highlight match what a recording captures; the exact
// capture filter is compiled by the backend (filters/check).
import type * as api from '@/api/client';
import type { DatasetCapture, DatasetFilter, DatasetGroup, DatasetMembers, DatasetProtocol, TopologyData } from '@/types/topology';
import { generateId } from '@/lib/ids';
import { displayNameFor, roleFor } from '@/catalog/catalog';
import { deviceOwnLevel, snapPurdueLevel, subnetLevel } from '@/lib/purdue';

export type Group = DatasetGroup;
export type Members = DatasetMembers;
export type Filter = DatasetFilter;

/** Filter chips, by the backend's protocol keys. */
export const PROTOCOLS: { key: DatasetProtocol; label: string; hint: string; group: 'Transport' | 'IT' | 'ICS' | 'Network' }[] = [
  { key: 'tcp', label: 'TCP', hint: 'tcp', group: 'Transport' },
  { key: 'udp', label: 'UDP', hint: 'udp', group: 'Transport' },
  { key: 'icmp', label: 'ICMP', hint: 'icmp, icmp6', group: 'Transport' },
  { key: 'arp', label: 'ARP', hint: 'arp', group: 'Transport' },
  { key: 'dns', label: 'DNS', hint: 'port 53', group: 'IT' },
  { key: 'http', label: 'HTTP', hint: 'tcp 80, 8080', group: 'IT' },
  { key: 'https', label: 'HTTPS', hint: 'tcp 443', group: 'IT' },
  { key: 'ssh', label: 'SSH', hint: 'tcp 22', group: 'IT' },
  { key: 'telnet', label: 'Telnet', hint: 'tcp 23', group: 'IT' },
  { key: 'ftp', label: 'FTP', hint: 'tcp 20–21', group: 'IT' },
  { key: 'smb', label: 'SMB', hint: 'tcp 445', group: 'IT' },
  { key: 'rdp', label: 'RDP', hint: 'tcp 3389', group: 'IT' },
  { key: 'ntp', label: 'NTP', hint: 'udp 123', group: 'IT' },
  { key: 'snmp', label: 'SNMP', hint: 'udp 161–162', group: 'IT' },
  { key: 'modbus', label: 'Modbus', hint: 'tcp 502', group: 'ICS' },
  { key: 'iec104', label: 'IEC-104', hint: 'tcp 2404', group: 'ICS' },
  { key: 's7', label: 'S7', hint: 'tcp 102', group: 'ICS' },
  { key: 'dnp3', label: 'DNP3', hint: 'port 20000', group: 'ICS' },
  { key: 'opcua', label: 'OPC UA', hint: 'tcp 4840', group: 'ICS' },
  { key: 'mqtt', label: 'MQTT', hint: 'tcp 1883', group: 'ICS' },
  { key: 'ospf', label: 'OSPF', hint: 'ip proto 89', group: 'Network' },
  { key: 'igmp', label: 'IGMP', hint: 'igmp', group: 'Network' },
];

const GROUP_PALETTE = 6;

/** A group's colour: its own, else by its place in the list. */
export function groupColor(groups: readonly Group[], id: string): string {
  const i = groups.findIndex((g) => g.id === id);
  const own = i >= 0 ? groups[i].color : '';
  if (own) return own;
  return `var(--chart-${((i < 0 ? 0 : i) % GROUP_PALETTE) + 1})`;
}

export function emptyMembers(): Members {
  return { nodes: [], links: [], subnets: [], sites: [], types: [], purdue_levels: [], only_types: [], exclude: [] };
}

export function emptyFilter(): Filter {
  return { mode: 'all', protocols: [], peers: [], ports: [], direction: 'both', raw: '' };
}

export function newGroup(name: string, members?: Partial<Members>): Group {
  return {
    id: generateId('grp'),
    name,
    color: '',
    members: { ...emptyMembers(), ...members },
    listen: 'devices',
    filter: emptyFilter(),
    display_filter: '',
    headers_only: false,
  };
}

/** A stored group with every field there. One stored without an id gets
 *  `g<n>` by its place, as the backend names it, so every reader agrees. */
export function completeGroup(g: Partial<Group> & { name?: string }, index = 0): Group {
  const base = newGroup(g.name || 'Group');
  return {
    ...base,
    ...g,
    id: g.id || `g${index + 1}`,
    name: g.name || base.name,
    color: g.color ?? '',
    members: { ...emptyMembers(), ...(g.members ?? {}) } as Members,
    filter: { ...emptyFilter(), ...(g.filter ?? {}) } as Filter,
    listen: g.listen === 'edge' ? 'edge' : 'devices',
    display_filter: g.display_filter ?? '',
    headers_only: g.headers_only ?? false,
  };
}

/** An older recipe's capture points as groups (as the backend reads them). */
export function fromCapture(capture: readonly DatasetCapture[]): Group[] {
  const out = new Map<string, Group>();
  for (const c of capture) {
    const key = `${(c.filter ?? '').trim()}|${c.headers_only ? 1 : 0}`;
    let g = out.get(key);
    if (!g) {
      const n = out.size;
      g = {
        ...newGroup(n ? `Capture points ${n + 1}` : 'Capture points'),
        id: n ? `capture-${n + 1}` : 'capture',
        headers_only: !!c.headers_only,
      };
      g.filter.raw = (c.filter ?? '').trim();
      out.set(key, g);
    }
    const t = c.target;
    if (t.kind === 'link') g.members.links.push(t.connection_id);
    else g.members.nodes.push(t.node_id);
  }
  return [...out.values()];
}

// ── the topology's devices ─────────────────────────────────────────

export interface Device {
  id: string;
  name: string;
  type: string;
  role: string;
  ip: string;
  site: string;
  siteName: string;
  /** Home subnet first, then the subnets its legs are in. */
  subnets: string[];
  level: number;
}

export function devicesOf(t: TopologyData): Device[] {
  const out = new Map<string, Device>();
  for (const site of t.sites) {
    for (const subnet of site.subnets) {
      for (const c of subnet.containers) {
        if (out.has(c.id)) continue;
        out.set(c.id, {
          id: c.id,
          name: c.name,
          type: c.type,
          role: roleFor(c.type),
          ip: c.ip,
          site: site.id,
          siteName: site.name,
          subnets: [subnet.id, ...(c.interfaces ?? []).map((l) => l.subnetId).filter(Boolean)],
          level: deviceOwnLevel(c) ?? subnetLevel(subnet),
        });
      }
    }
  }
  return [...out.values()];
}

/** The group's devices, in topology order (union, then only, then except). */
export function groupMembers(g: Group, devices: readonly Device[], t: TopologyData): string[] {
  const m = g.members;
  const nodes = new Set(m.nodes);
  const subnets = new Set(m.subnets);
  const sites = new Set(m.sites);
  const types = new Set(m.types);
  const levels = new Set(m.purdue_levels.map(snapPurdueLevel));
  const only = new Set(m.only_types);
  const exclude = new Set(m.exclude);
  const siteSubnets = new Set(t.sites.filter((s) => sites.has(s.id)).flatMap((s) => s.subnets.map((x) => x.id)));
  return devices
    .filter((d) => {
      const picked = nodes.has(d.id) || d.subnets.some((s) => subnets.has(s) || siteSubnets.has(s)) || sites.has(d.site) || types.has(d.type) || levels.has(d.level);
      return picked && (!only.size || only.has(d.type)) && !exclude.has(d.id);
    })
    .map((d) => d.id);
}

// ── capture points ─────────────────────────────────────────────────

/** A link as far as placing capture points goes. */
export interface Link { id: string; cd: string; ends: { node: string; iface?: string }[] }

/** The deployed lab's links, else what the topology says (device connections;
 *  a subnet or site connection joins the two gateways). */
export function linksOf(t: TopologyData, deployed: api.DeployedInterfaces | null): Link[] {
  if (deployed) {
    return deployed.links.map((l) => ({
      id: l.connection_id ?? '',
      cd: l.collision_domain,
      ends: l.endpoints.map((e) => ({ node: String(e.node), iface: e.interface ?? undefined })),
    }));
  }
  const gw = new Map<string, string>();
  const siteGw = new Map<string, string>();
  for (const site of t.sites) {
    for (const sub of site.subnets) {
      const r = sub.containers.find((c) => roleFor(c.type) === 'router');
      if (r) {
        gw.set(sub.id, r.id);
        if (!siteGw.has(site.id)) siteGw.set(site.id, r.id);
      }
    }
  }
  const out: Link[] = [];
  const add = (id: string, a?: string, b?: string) => { if (a && b && a !== b) out.push({ id, cd: id, ends: [{ node: a }, { node: b }] }); };
  for (const site of t.sites) {
    for (const sub of site.subnets) for (const c of sub.connections) add(c.id ?? '', c.from, c.to);
    for (const c of site.subnetConnections ?? []) add(c.id ?? '', gw.get(c.from), gw.get(c.to));
  }
  for (const c of t.siteConnections ?? []) add(c.id ?? '', siteGw.get(c.from), siteGw.get(c.to));
  return out;
}

const RANK: Record<string, number> = { host: 0, router: 1, switch: 2 };

export interface Point { node: string; iface?: string; link: string }

/** Where a group captures: every link a member is on, once, at a member's end
 *  (a host before a router before a switch); at the edge only links with a
 *  member on one end and not the other; hand-picked links as they are. */
export function groupPoints(g: Group, members: readonly string[], links: readonly Link[], devices: readonly Device[]): Point[] {
  const mine = new Set(members);
  const role = new Map(devices.map((d) => [d.id, d.role]));
  const picked = new Set(g.members.links);
  const out: Point[] = [];
  const seen = new Set<string>();
  for (const l of links) {
    const inside = l.ends.filter((e) => mine.has(e.node));
    const outside = l.ends.filter((e) => !mine.has(e.node));
    const take = inside.length > 0 && (g.listen === 'edge' ? outside.length > 0 : true);
    if (!(take || picked.has(l.id)) || !l.ends.length || seen.has(l.cd)) continue;
    seen.add(l.cd);
    const end = inside.length
      ? [...inside].sort((a, b) => (RANK[role.get(a.node) ?? 'host'] ?? 0) - (RANK[role.get(b.node) ?? 'host'] ?? 0))[0]
      : l.ends[0];
    out.push({ node: end.node, iface: end.iface, link: l.id });
  }
  return out;
}

// ── reading a group ────────────────────────────────────────────────

export interface Names { device: (id: string) => string; subnet: (id: string) => string; site: (id: string) => string; group: (id: string) => string }

export function namesOf(t: TopologyData, groups: readonly Group[]): Names {
  const devices = new Map<string, string>();
  const subnets = new Map<string, string>();
  const sites = new Map<string, string>();
  for (const site of t.sites) {
    sites.set(site.id, site.name);
    for (const sub of site.subnets) {
      subnets.set(sub.id, sub.name);
      for (const c of sub.containers) devices.set(c.id, c.name);
    }
  }
  const gn = new Map(groups.map((g) => [g.id, g.name]));
  return {
    device: (id) => devices.get(id) ?? id,
    subnet: (id) => subnets.get(id) ?? id,
    site: (id) => sites.get(id) ?? id,
    group: (id) => gn.get(id) ?? id,
  };
}

/** A protocol key's name ("modbus" → "Modbus"). */
export function protocolLabel(key: string): string {
  return PROTOCOLS.find((p) => p.key === key)?.label ?? key;
}

/** "8443" or "8000-8100" as a port chip's value, else null. */
export function parsePort(text: string): string | null {
  const m = /^\s*(\d{1,5})(?:\s*-\s*(\d{1,5}))?\s*$/.exec(text);
  if (!m) return null;
  const lo = Number(m[1]);
  const hi = m[2] ? Number(m[2]) : lo;
  if (lo > 65535 || hi > 65535 || lo > hi) return null;
  return lo === hi ? String(lo) : `${lo}-${hi}`;
}

/** The filter in a few words ("TCP, port 502 only · with Servers · inbound"). */
export function filterSummary(f: Filter, names: Names): string {
  const parts: string[] = [];
  const keys = [...f.protocols.map(protocolLabel), ...f.ports.map((p) => `port ${p}`)];
  if (keys.length && f.mode === 'only') parts.push(`${keys.join(', ')} only`);
  if (keys.length && f.mode === 'except') parts.push(`no ${keys.join(', ')}`);
  if (f.peers.length) {
    const peer = (p: Filter['peers'][number]) => (p.kind === 'node' ? names.device(p.id) : p.kind === 'group' ? names.group(p.id) : p.kind === 'subnet' ? names.subnet(p.id) : names.site(p.id));
    parts.push(`with ${f.peers.slice(0, 2).map(peer).join(', ')}${f.peers.length > 2 ? ` +${f.peers.length - 2}` : ''}`);
  }
  if (f.direction !== 'both') parts.push(f.direction === 'in' ? 'inbound' : 'outbound');
  if (f.raw.trim()) parts.push('custom');
  return parts.join(' · ');
}

/** The member rules as chips: what each is, and how to remove it. */
export interface MemberChip { key: keyof Members; value: string | number; text: string; kind: 'subnet' | 'site' | 'type' | 'level' | 'device' | 'link' | 'only' | 'except' }

export function memberChips(m: Members, names: Names, linkName: (id: string) => string): MemberChip[] {
  return [
    ...m.subnets.map((v) => ({ key: 'subnets' as const, value: v, text: names.subnet(v), kind: 'subnet' as const })),
    ...m.sites.map((v) => ({ key: 'sites' as const, value: v, text: names.site(v), kind: 'site' as const })),
    ...m.types.map((v) => ({ key: 'types' as const, value: v, text: displayNameFor(v), kind: 'type' as const })),
    ...m.purdue_levels.map((v) => ({ key: 'purdue_levels' as const, value: v, text: `L${v}`, kind: 'level' as const })),
    ...m.nodes.map((v) => ({ key: 'nodes' as const, value: v, text: names.device(v), kind: 'device' as const })),
    ...m.links.map((v) => ({ key: 'links' as const, value: v, text: linkName(v), kind: 'link' as const })),
  ];
}

/** Problems that keep a group from recording. */
export function groupProblem(g: Group, members: readonly string[], points: readonly Point[], groups: readonly Group[], t: TopologyData): string | null {
  if (!g.name.trim()) return 'No name';
  if (!members.length && !g.members.links.length) return 'No devices';
  if (!points.length) return g.listen === 'edge' ? 'No links at its edge' : 'No links to capture';
  for (const p of g.filter.ports) if (!/^\d{1,5}(-\d{1,5})?$/.test(p)) return `Invalid port ${p}`;
  const subnets = new Set(t.sites.flatMap((s) => s.subnets.map((x) => x.id)));
  const sites = new Set(t.sites.map((s) => s.id));
  const ids = new Set(groups.map((x) => x.id));
  for (const p of g.filter.peers) {
    const ok = p.kind === 'group' ? ids.has(p.id) : p.kind === 'subnet' ? subnets.has(p.id) : p.kind === 'site' ? sites.has(p.id) : true;
    if (!ok) return 'Filter names something removed';
  }
  return null;
}

/** Add whatever the canvas has selected: devices by id, subnet and site
 *  cards as their subnet or site, links by connection. */
export function addSelection(m: Members, selection: { nodeIds: readonly string[]; edgeIds: readonly string[] }, t: TopologyData, connections: ReadonlySet<string>): number {
  const subnetIds = new Set(t.sites.flatMap((s) => s.subnets.map((x) => x.id)));
  const siteIds = new Set(t.sites.map((s) => s.id));
  const deviceIds = new Set(t.sites.flatMap((s) => s.subnets.flatMap((x) => x.containers.map((c) => c.id))));
  let added = 0;
  const push = (list: string[], id: string) => { if (!list.includes(id)) { list.push(id); added++; } };
  for (const id of selection.nodeIds) {
    if (deviceIds.has(id)) {
      push(m.nodes, id);
      m.exclude = m.exclude.filter((x) => x !== id);
    } else if (subnetIds.has(id)) push(m.subnets, id);
    else if (siteIds.has(id)) push(m.sites, id);
  }
  for (const id of selection.edgeIds) if (connections.has(id)) push(m.links, id);
  return added;
}

// ── activity targets ──────────────────────────────────────────────

/** The devices a target set names (mirrors the backend's targets_resolver):
 *  its devices, its groups' members, its subnets' hosts (a leg counts;
 *  routers and switches only when named), in topology order. */
export function targetDevices(
  t: { nodes?: readonly string[]; groups?: readonly string[]; subnets?: readonly string[] } | undefined,
  groups: readonly Group[],
  devices: readonly Device[],
  topology: TopologyData,
): string[] {
  if (!t) return [];
  const picked = new Set(t.nodes ?? []);
  for (const gid of t.groups ?? []) {
    const g = groups.find((x) => x.id === gid);
    if (g) for (const id of groupMembers(g, devices, topology)) picked.add(id);
  }
  const subnets = new Set(t.subnets ?? []);
  if (subnets.size) {
    for (const d of devices) if (d.role === 'host' && d.subnets.some((s) => subnets.has(s))) picked.add(d.id);
  }
  return devices.filter((d) => picked.has(d.id)).map((d) => d.id);
}

export function hasTargets(t: { nodes?: readonly string[]; groups?: readonly string[]; subnets?: readonly string[] } | undefined): boolean {
  return !!t && !!((t.nodes?.length ?? 0) + (t.groups?.length ?? 0) + (t.subnets?.length ?? 0));
}

/** Group, subnet and device names in a few words ("Office", "web-1, web-2", "Office +2"). */
export function describeTargets(t: { nodes: readonly string[]; groups: readonly string[]; subnets: readonly string[] }, names: Names): string {
  const parts = [...t.groups.map(names.group), ...t.subnets.map(names.subnet), ...t.nodes.map(names.device)];
  if (!parts.length) return '?';
  return parts.length <= 2 ? parts.join(', ') : `${parts[0]} +${parts.length - 1}`;
}
