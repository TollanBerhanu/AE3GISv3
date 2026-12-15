import { useEffect, useMemo, useState } from 'react';
import {
  Boxes, Building2, Cable, ChevronDown, ChevronRight, Copy, Crosshair, Ellipsis, Hash, Layers, MousePointerSquareDashed, Network, Plus, Server, Shapes, Trash2, X,
} from 'lucide-react';
import * as api from '@/api/client';
import { useAppStore } from '@/store';
import { useAppShallow } from '@/store/selectors';
import { cn } from '@/lib/cn';
import { PURDUE_LEVELS } from '@/lib/purdue';
import { displayNameFor, labelFor, typeOptions } from '@/catalog/catalog';
import { CommitInput } from '@/shell/inspector/CommitInput';
import { Button, DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger, IconButton, MultiSelect, Tooltip } from '@/ui';
import { generateId } from '@/lib/ids';
import type { DatasetPeer, DatasetProtocol } from '@/types/topology';
import {
  PROTOCOLS, addSelection, filterSummary, groupColor, memberChips, namesOf, newGroup, parsePort, protocolLabel,
  type Device, type Filter, type Group, type Members, type Names,
} from '../groups';
import type { GroupView, Recipe, RecipeContext } from '../model';
import type { LinkChoice } from '../useLinkChoices';
import { Card, Disclosure, EmptyHint, Field, Segmented } from '../parts';
import { Chip, ChipPicker, type PickChip, type PickSection } from '../TargetPicker';

const SUBTITLE = 'Which devices to record. Each group is captured into its own folder of the dataset.';
const POINTS_TIP = 'A capture point is one network link whose packets are recorded.';

const TIPS = {
  devices: 'The devices captured together. Search for subnets, sites, device types, Purdue levels, devices or links, or select them on the canvas and click Selection.',
  captureAt:
    'Every device: each link a member is on, captured once (on the host’s side, so nothing is recorded twice). Group boundary: only the links between the group and the rest of the network: fewer capture points, and only traffic that enters or leaves the group.',
  traffic: 'What is written to disk. Pick protocols, or type a port or a range (502, 8000-8100); a port matches either end of a connection.',
  types: 'Keep only these device types among the devices above, e.g. the workstations of a subnet.',
  peers: 'Keep only packets exchanged with these devices, groups or subnets, e.g. only the traffic between Office and Servers.',
  direction: 'Relative to the group’s devices: inbound is what they receive, outbound what they send. At the group boundary: into or out of the group.',
  packets: 'Headers only keeps the first 128 bytes of each packet: much smaller files with the same flows and features, but no payloads.',
  captureFilter: 'A tcpdump (BPF) filter, combined with the settings above. E.g. not host 10.0.0.9',
  displayFilter:
    'A Wireshark display filter, applied when the dataset is built, to the saved packets. It can match protocol fields (modbus.func_code == 5, http.request.method == "POST"), and can be changed with Rebuild without recording again.',
};

/** The capture groups: devices captured together, each into its own folder of
 *  the dataset. One opens at a time; the canvas marks its members. */
export function GroupsCard({ recipe, views, ctx, links, edit, problem }: {
  recipe: Recipe;
  views: GroupView[];
  ctx: RecipeContext;
  links: LinkChoice[];
  edit: (change: (r: Recipe) => void) => void;
  problem?: boolean;
}) {
  const { activeGroupId, selection } = useAppShallow((s) => ({ activeGroupId: s.activeGroupId, selection: s.selection }));
  const st = () => useAppStore.getState();
  const names = useMemo(() => namesOf(ctx.topology, recipe.groups), [ctx.topology, recipe.groups]);
  const points = views.reduce((n, v) => n + v.points.length, 0);

  const selected = selection.nodeIds.length + selection.edgeIds.length;
  const push = (g: Group) => {
    edit((r) => { r.groups.push(g); });
    st().setActiveGroup(g.id);
  };
  const add = () => {
    const g = newGroup(`Group ${recipe.groups.length + 1}`);
    if (selected) addSelection(g.members, selection, ctx.topology, ctx.connections);
    push(g);
  };
  // Every subnet of the topology: every device, captured on each of its links.
  const addEverything = () => push(newGroup('All devices', { subnets: ctx.topology.sites.flatMap((s) => s.subnets.map((x) => x.id)) }));

  return (
    <Card
      title="Capture groups"
      step={1}
      subtitle={SUBTITLE}
      hint={recipe.groups.length ? (
        <Tooltip content={POINTS_TIP} side="top">
          <span className="cursor-help underline decoration-dotted decoration-fg-subtle underline-offset-2" tabIndex={0}>
            {points.toLocaleString()} capture point{points === 1 ? '' : 's'}
          </span>
        </Tooltip>
      ) : undefined}
      problem={problem}
      action={<Button size="xs" variant="ghost" onClick={add}><Plus /> Group</Button>}
    >
      {views.length ? (
        <ul className="space-y-1.5" onMouseLeave={() => st().setPreviewGroup(null)}>
          {views.map((v, i) => (
            <GroupItem
              key={v.group.id}
              view={v}
              color={groupColor(recipe.groups, v.group.id)}
              open={activeGroupId === v.group.id}
              onToggle={() => st().setActiveGroup(activeGroupId === v.group.id ? null : v.group.id)}
              recipe={recipe}
              ctx={ctx}
              links={links}
              names={names}
              edit={(change) => edit((r) => { change(r.groups[i]); })}
              onRemove={() => { if (activeGroupId === v.group.id) st().setActiveGroup(null); edit((r) => { r.groups.splice(i, 1); }); }}
              onDuplicate={() => edit((r) => { r.groups.splice(i + 1, 0, { ...structuredClone(v.group), id: generateId('grp'), name: `${v.group.name} copy` }); })}
            />
          ))}
        </ul>
      ) : (
        <EmptyHint text="Pick the devices whose traffic you want to record. Start with the whole lab, or select devices or subnets on the canvas.">
          <Button size="xs" variant="secondary" onClick={addEverything}><Network /> Every device</Button>
          {selected ? (
            <Button size="xs" variant="secondary" onClick={add}><MousePointerSquareDashed /> From selection ({selected})</Button>
          ) : (
            <Button size="xs" variant="ghost" onClick={add}><Plus /> New group</Button>
          )}
        </EmptyHint>
      )}
    </Card>
  );
}

function GroupItem({ view, color, open, onToggle, recipe, ctx, links, names, edit, onRemove, onDuplicate }: {
  view: GroupView;
  color: string;
  open: boolean;
  onToggle: () => void;
  recipe: Recipe;
  ctx: RecipeContext;
  links: LinkChoice[];
  names: Names;
  edit: (change: (g: Group) => void) => void;
  onRemove: () => void;
  onDuplicate: () => void;
}) {
  const { group: g, members, points, problem } = view;
  const st = () => useAppStore.getState();
  const flt = filterSummary(g.filter, names);
  const summary = [
    `${members.length.toLocaleString()} device${members.length === 1 ? '' : 's'}`,
    g.listen === 'edge' ? 'boundary' : '',
    flt,
    g.headers_only ? 'headers' : '',
  ].filter(Boolean).join(' · ');
  return (
    <li
      className={cn('group/grp rounded-md border bg-surface', open ? 'border-border-strong' : problem ? 'border-warning/50' : 'border-border')}
      onMouseEnter={() => { if (!open) st().setPreviewGroup(g.id); }}
    >
      <div className="flex min-w-0 items-center gap-1.5 py-1 pl-2 pr-1 text-xs">
        <button type="button" onClick={onToggle} aria-expanded={open} className="flex min-w-0 flex-1 items-center gap-1.5 text-left outline-none focus-visible:ring-2 focus-visible:ring-accent/40">
          {open ? <ChevronDown className="size-3.5 shrink-0 text-fg-subtle" /> : <ChevronRight className="size-3.5 shrink-0 text-fg-subtle" />}
          <span className="size-2.5 shrink-0 rounded-full" style={{ background: color }} aria-hidden />
          <span className="min-w-0 shrink truncate font-medium text-fg">{g.name}</span>
          <span className="min-w-0 flex-1 truncate text-2xs text-fg-muted">{summary}</span>
          <span className="shrink-0 text-2xs tabular-nums text-fg-subtle" title={POINTS_TIP}>{points.length.toLocaleString()} point{points.length === 1 ? '' : 's'}</span>
        </button>
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <IconButton label="Group actions" size="icon-xs" className="opacity-60 group-hover/grp:opacity-100"><Ellipsis /></IconButton>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end">
            <DropdownMenuItem onSelect={() => st().focusGroup(g.id)}><Crosshair /> Show on canvas</DropdownMenuItem>
            <DropdownMenuItem onSelect={onDuplicate}><Copy /> Duplicate</DropdownMenuItem>
            <DropdownMenuSeparator />
            <DropdownMenuItem variant="danger" onSelect={onRemove}><Trash2 /> Remove</DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      </div>
      {open ? (
        <GroupEditor view={view} recipe={recipe} ctx={ctx} links={links} names={names} edit={edit} />
      ) : problem ? (
        <p className="px-2 pb-1 text-2xs text-warning">{problem}</p>
      ) : null}
    </li>
  );
}

function GroupEditor({ view, recipe, ctx, links, names, edit }: {
  view: GroupView;
  recipe: Recipe;
  ctx: RecipeContext;
  links: LinkChoice[];
  names: Names;
  edit: (change: (g: Group) => void) => void;
}) {
  const { group: g, members, points, problem } = view;
  const selection = useAppStore((s) => s.selection);
  const verdict = useFilterVerdict(recipe, g, !problem);
  const selected = selection.nodeIds.length + selection.edgeIds.length;
  const setMembers = (change: (m: Members) => void) => edit((x) => { change(x.members); });
  const setFilter = (change: (f: Filter) => void) => edit((x) => { change(x.filter); });
  const f = g.filter;
  const more = [g.members.only_types.length, f.peers.length, f.direction !== 'both', g.headers_only, f.raw.trim(), g.display_filter.trim()].filter(Boolean).length;
  const verdictError = verdict ? verdictProblem(verdict) : '';

  return (
    <div className="space-y-2 border-t border-border/70 px-2 pb-2 pt-2">
      <Field label="Name">
        <CommitInput className="h-6 text-xs" value={g.name} onCommit={(name) => edit((x) => { x.name = name; })} validate={(v) => (v.trim() ? null : 'Name required')} aria-label="Group name" />
      </Field>

      <Field label="Devices" tip={TIPS.devices}>
        <MemberPicker
          members={g.members}
          ctx={ctx}
          links={links}
          names={names}
          onChange={setMembers}
          after={
            <Button
              size="xs"
              variant="ghost"
              className="h-6 px-1.5 text-fg-muted"
              disabled={!selected}
              title={selected ? 'Add what is selected on the canvas' : 'Select devices, subnets or links on the canvas first'}
              onClick={() => setMembers((m) => { addSelection(m, selection, ctx.topology, ctx.connections); })}
            >
              <MousePointerSquareDashed /> Selection{selected ? ` (${selected})` : ''}
            </Button>
          }
        />
        <MemberList members={members} devices={ctx.devices} excluded={g.members.exclude} names={names} onExclude={(id) => setMembers((m) => { if (!m.exclude.includes(id)) m.exclude.push(id); m.nodes = m.nodes.filter((x) => x !== id); })} onInclude={(id) => setMembers((m) => { m.exclude = m.exclude.filter((x) => x !== id); })} />
      </Field>

      <Field label="Capture at" tip={TIPS.captureAt}>
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
          <Segmented
            label="Capture at"
            value={g.listen}
            onChange={(listen) => edit((x) => { x.listen = listen; })}
            options={[
              { value: 'devices', label: 'Every device' },
              { value: 'edge', label: 'Group boundary' },
            ]}
          />
          <span className="text-2xs tabular-nums text-fg-subtle">{points.length.toLocaleString()} point{points.length === 1 ? '' : 's'}</span>
        </div>
      </Field>

      <Field label="Traffic" tip={TIPS.traffic}>
        <Segmented
          label="Traffic"
          value={f.mode}
          onChange={(mode) => setFilter((x) => { x.mode = mode; })}
          options={[
            { value: 'all', label: 'All' },
            { value: 'only', label: 'Only' },
            { value: 'except', label: 'All except' },
          ]}
        />
        {f.mode !== 'all' ? <ProtocolPicker filter={f} onChange={setFilter} /> : null}
      </Field>

      <Disclosure count={more}>
        <Field label="Device types" tip={TIPS.types}>
          <MultiSelect
            size="sm"
            className="h-6 w-full"
            value={g.members.only_types}
            onValueChange={(v) => setMembers((m) => { m.only_types = v; })}
            options={typeOptions.map((o) => ({ value: o.value, label: o.label }))}
            placeholder="Any type"
            aria-label="Device types"
          />
        </Field>
        <Field label="Peers" tip={TIPS.peers}>
          <PeerPicker filter={f} groupId={g.id} recipe={recipe} ctx={ctx} onChange={setFilter} />
        </Field>
        <Field label="Direction" tip={TIPS.direction}>
          <Segmented
            label="Direction"
            value={f.direction}
            onChange={(direction) => setFilter((x) => { x.direction = direction; })}
            options={[
              { value: 'both', label: 'Both' },
              { value: 'in', label: 'Inbound' },
              { value: 'out', label: 'Outbound' },
            ]}
          />
        </Field>
        <Field label="Packet data" tip={TIPS.packets}>
          <Segmented
            label="Packet data"
            value={g.headers_only ? 'headers' : 'full'}
            onChange={(v) => edit((x) => { x.headers_only = v === 'headers'; })}
            options={[
              { value: 'full', label: 'Full' },
              { value: 'headers', label: 'Headers only' },
            ]}
          />
        </Field>
        <Field label="Capture filter" tip={TIPS.captureFilter}>
          <CommitInput className="h-6 font-mono text-xs" value={f.raw} onCommit={(raw) => setFilter((x) => { x.raw = raw.trim(); })} placeholder="tcpdump syntax" aria-label="Capture filter" spellCheck={false} />
        </Field>
        <Field label="Display filter" tip={TIPS.displayFilter}>
          <CommitInput className="h-6 font-mono text-xs" value={g.display_filter} onCommit={(display_filter) => edit((x) => { x.display_filter = display_filter.trim(); })} placeholder="Wireshark syntax" aria-label="Display filter" spellCheck={false} />
        </Field>
        {verdict && !verdictError ? (
          <p className="break-all text-2xs text-fg-muted" aria-live="polite">
            <span className="text-fg-subtle">Compiled: </span>
            <code className="font-mono text-fg">{verdict.compiled || 'everything'}</code>
            {verdict.direction ? <span className="text-fg-subtle"> · {verdict.direction === 'in' ? 'inbound' : 'outbound'}</span> : null}
            {verdict.display && !verdict.display.checked && g.display_filter ? <span className="block text-fg-subtle">The display filter could not be checked here.</span> : null}
          </p>
        ) : null}
      </Disclosure>

      {problem ? <p className="text-2xs text-warning">{problem}</p> : verdictError ? <p className="text-2xs text-warning" aria-live="polite">{verdictError}</p> : null}
    </div>
  );
}

const CHIP_ICON: Record<string, React.ReactNode> = {
  subnet: <Network />,
  site: <Building2 />,
  type: <Shapes />,
  level: <Layers />,
  device: <Server />,
  link: <Cable />,
};

/** The group's members as chips, and one search over subnets, sites, types,
 *  Purdue levels, devices and links to add more. */
function MemberPicker({ members: m, ctx, links, names, onChange, after }: {
  members: Members;
  ctx: RecipeContext;
  links: LinkChoice[];
  names: Names;
  onChange: (change: (m: Members) => void) => void;
  after: React.ReactNode;
}) {
  const t = ctx.topology;
  const linkName = (id: string) => {
    const l = links.find((x) => x.id === id);
    return l ? `${names.device(l.from)} ↔ ${names.device(l.to)}` : 'removed link';
  };
  const toggle = <K extends keyof Members>(key: K, value: Members[K][number]) =>
    onChange((x) => {
      const list = x[key] as Members[K][number][];
      const at = list.indexOf(value);
      if (at >= 0) list.splice(at, 1);
      else list.push(value);
    });
  const chips: PickChip[] = memberChips(m, names, linkName).map((c) => ({
    key: `${c.key}:${c.value}`,
    text: c.text,
    icon: CHIP_ICON[c.kind],
    onRemove: () => toggle(c.key, c.value as never),
  }));
  const count = (pred: (d: Device) => boolean) => ctx.devices.filter(pred).length;
  const subnets = t.sites.flatMap((s) => s.subnets.map((x) => ({ id: x.id, name: x.name, cidr: x.cidr, site: s.name })));
  const types = [...new Set(ctx.devices.map((d) => d.type))].sort();
  const sections: PickSection[] = [
    {
      heading: 'Subnets',
      options: subnets.map((s) => ({
        key: s.id, label: s.name, detail: `${s.cidr ?? ''} · ${count((d) => d.subnets.includes(s.id))}`, search: `${s.name} ${s.cidr} ${s.site}`,
        icon: <Network />, on: m.subnets.includes(s.id), onSelect: () => toggle('subnets', s.id),
      })),
    },
    {
      heading: 'Sites',
      options: t.sites.length > 1 ? t.sites.map((s) => ({
        key: s.id, label: s.name, detail: String(count((d) => d.site === s.id)), search: s.name,
        icon: <Building2 />, on: m.sites.includes(s.id), onSelect: () => toggle('sites', s.id),
      })) : [],
    },
    {
      heading: 'Device types',
      options: types.map((ty) => ({
        key: ty, label: displayNameFor(ty), detail: String(count((d) => d.type === ty)), search: `${ty} ${labelFor(ty)}`,
        icon: <Shapes />, on: m.types.includes(ty), onSelect: () => toggle('types', ty),
      })),
    },
    {
      heading: 'Purdue levels',
      options: PURDUE_LEVELS.map((lv) => ({
        key: String(lv.level), label: `${lv.label} · ${lv.name}`, search: `purdue level ${lv.label} ${lv.name} ${lv.zone}`,
        icon: <Layers />, on: m.purdue_levels.includes(lv.level), onSelect: () => toggle('purdue_levels', lv.level),
      })),
    },
    {
      heading: 'Devices',
      options: ctx.devices.map((d) => ({
        key: d.id, label: d.name, detail: d.ip, search: `${d.name} ${d.ip} ${d.type}`,
        icon: <Server />, on: m.nodes.includes(d.id), onSelect: () => toggle('nodes', d.id),
      })),
    },
    {
      heading: 'Links',
      options: links.map((l) => ({
        key: l.id, label: `${names.device(l.from)} ↔ ${names.device(l.to)}`, search: `link ${names.device(l.from)} ${names.device(l.to)}`,
        icon: <Cable />, on: m.links.includes(l.id), onSelect: () => toggle('links', l.id),
      })),
    },
  ];
  return <ChipPicker chips={chips} sections={sections} ariaLabel="Devices" searchPlaceholder="Search subnets, types, devices…" after={after} />;
}

/** Protocols and ports as chips; one search adds either (a typed number or range is a port). */
function ProtocolPicker({ filter: f, onChange }: { filter: Filter; onChange: (change: (f: Filter) => void) => void }) {
  const toggleProtocol = (k: DatasetProtocol) => onChange((x) => { x.protocols = x.protocols.includes(k) ? x.protocols.filter((p) => p !== k) : [...x.protocols, k]; });
  const togglePort = (p: string) => onChange((x) => { x.ports = x.ports.includes(p) ? x.ports.filter((y) => y !== p) : [...x.ports, p]; });
  const chips: PickChip[] = [
    ...f.protocols.map((k) => ({ key: `p:${k}`, text: protocolLabel(k), onRemove: () => toggleProtocol(k) })),
    ...f.ports.map((p) => ({ key: `n:${p}`, text: `Port ${p}`, icon: <Hash />, onRemove: () => togglePort(p) })),
  ];
  const sections: PickSection[] = (['Transport', 'IT', 'ICS', 'Network'] as const).map((grp) => ({
    heading: grp,
    options: PROTOCOLS.filter((p) => p.group === grp).map((p) => ({
      key: p.key, label: p.label, detail: p.hint, search: `${p.label} ${p.key} ${p.hint}`, on: f.protocols.includes(p.key), onSelect: () => toggleProtocol(p.key),
    })),
  }));
  return (
    <ChipPicker
      chips={chips}
      sections={sections}
      ariaLabel="Protocols and ports"
      addLabel="Protocol or port"
      searchPlaceholder="Protocol, or a port like 8443"
      emptyText={f.mode === 'only' ? 'Nothing yet' : undefined}
      fromText={(text) => {
        const port = parsePort(text);
        return port ? { key: `port:${port}`, label: `Port ${port}`, search: port, icon: <Hash />, on: f.ports.includes(port), onSelect: () => togglePort(port) } : null;
      }}
    />
  );
}

/** The devices, groups, subnets or sites the group's packets must be exchanged with. */
function PeerPicker({ filter: f, groupId, recipe, ctx, onChange }: {
  filter: Filter;
  groupId: string;
  recipe: Recipe;
  ctx: RecipeContext;
  onChange: (change: (f: Filter) => void) => void;
}) {
  const t = ctx.topology;
  const has = (p: DatasetPeer) => f.peers.some((x) => x.kind === p.kind && x.id === p.id);
  const toggle = (p: DatasetPeer) => onChange((x) => { x.peers = has(p) ? x.peers.filter((y) => !(y.kind === p.kind && y.id === p.id)) : [...x.peers, p]; });
  const names = namesOf(t, recipe.groups);
  const chips: PickChip[] = f.peers.map((p) => ({
    key: `${p.kind}:${p.id}`,
    text: p.kind === 'node' ? names.device(p.id) : p.kind === 'group' ? names.group(p.id) : p.kind === 'subnet' ? names.subnet(p.id) : names.site(p.id),
    icon: p.kind === 'node' ? <Server /> : p.kind === 'group' ? <Boxes /> : p.kind === 'subnet' ? <Network /> : <Building2 />,
    onRemove: () => toggle(p),
  }));
  const others = recipe.groups.filter((g) => g.id !== groupId);
  const sections: PickSection[] = [
    { heading: 'Capture groups', options: others.map((g) => ({ key: g.id, label: g.name, search: g.name, icon: <Boxes />, on: has({ kind: 'group', id: g.id }), onSelect: () => toggle({ kind: 'group', id: g.id }) })) },
    { heading: 'Subnets', options: t.sites.flatMap((s) => s.subnets.map((x) => ({ key: x.id, label: x.name, detail: x.cidr, search: `${x.name} ${x.cidr}`, icon: <Network />, on: has({ kind: 'subnet', id: x.id }), onSelect: () => toggle({ kind: 'subnet', id: x.id }) }))) },
    { heading: 'Sites', options: t.sites.length > 1 ? t.sites.map((s) => ({ key: s.id, label: s.name, search: s.name, icon: <Building2 />, on: has({ kind: 'site', id: s.id }), onSelect: () => toggle({ kind: 'site', id: s.id }) })) : [] },
    { heading: 'Devices', options: ctx.devices.filter((d) => d.ip).map((d) => ({ key: d.id, label: d.name, detail: d.ip, search: `${d.name} ${d.ip}`, icon: <Server />, on: has({ kind: 'node', id: d.id }), onSelect: () => toggle({ kind: 'node', id: d.id }) })) },
  ];
  return <ChipPicker chips={chips} sections={sections} ariaLabel="Peers" emptyText="Anyone" searchPlaceholder="Search groups, subnets, devices…" />;
}

const LIST_LIMIT = 150;

/** The group's devices by subnet, each removable; the excluded ones below. */
function MemberList({ members, devices, excluded, names, onExclude, onInclude }: {
  members: string[];
  devices: readonly Device[];
  excluded: string[];
  names: Names;
  onExclude: (id: string) => void;
  onInclude: (id: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const [q, setQ] = useState('');
  const byId = useMemo(() => new Map(devices.map((d) => [d.id, d])), [devices]);
  if (!members.length && !excluded.length) return null;
  const needle = q.trim().toLowerCase();
  const shown = members.map((id) => byId.get(id)).filter((d): d is Device => !!d && (!needle || `${d.name} ${d.ip} ${d.type}`.toLowerCase().includes(needle)));
  const bySubnet = new Map<string, Device[]>();
  for (const d of shown.slice(0, LIST_LIMIT)) bySubnet.set(d.subnets[0], [...(bySubnet.get(d.subnets[0]) ?? []), d]);
  return (
    <div className="text-2xs">
      <button type="button" className="flex items-center gap-1 rounded text-fg-muted outline-none hover:text-fg focus-visible:ring-2 focus-visible:ring-accent/40" onClick={() => setOpen((o) => !o)} aria-expanded={open}>
        {open ? <ChevronDown className="size-3" /> : <ChevronRight className="size-3" />}
        {members.length.toLocaleString()} device{members.length === 1 ? '' : 's'}
        {excluded.length ? <span className="text-fg-subtle">· {excluded.length} excluded</span> : null}
      </button>
      {open ? (
        <div className="mt-1 space-y-1 rounded-md border border-border bg-surface-2/40 p-1.5">
          {members.length > 12 ? (
            <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Filter devices" aria-label="Filter devices" className="h-6 w-full rounded border border-border bg-surface px-1.5 text-2xs outline-none focus:border-accent" />
          ) : null}
          <div className="max-h-48 space-y-1 overflow-y-auto">
            {[...bySubnet.entries()].map(([sub, list]) => (
              <div key={sub}>
                <div className="text-[10px] font-medium uppercase tracking-wide text-fg-subtle">{names.subnet(sub)}</div>
                {list.map((d) => (
                  <div key={d.id} className="group/m flex items-center gap-1.5 rounded px-1 hover:bg-hover">
                    <span className="truncate text-fg">{d.name}</span>
                    <span className="font-mono text-fg-subtle">{d.ip}</span>
                    <span className="text-fg-subtle">{labelFor(d.type)}</span>
                    <button type="button" className="ml-auto text-fg-subtle opacity-0 hover:text-fg group-hover/m:opacity-100 focus-visible:opacity-100" onClick={() => onExclude(d.id)} aria-label={`Exclude ${d.name}`} title="Exclude">
                      <X className="size-3" />
                    </button>
                  </div>
                ))}
              </div>
            ))}
            {shown.length > LIST_LIMIT ? <p className="text-fg-subtle">…and {(shown.length - LIST_LIMIT).toLocaleString()} more</p> : null}
            {excluded.length ? (
              <div className="pt-1">
                <div className="text-[10px] font-medium uppercase tracking-wide text-fg-subtle">Excluded</div>
                <div className="flex flex-wrap gap-1 pt-0.5">
                  {excluded.map((id) => <Chip key={id} icon={<Server />} text={names.device(id)} onRemove={() => onInclude(id)} />)}
                </div>
              </div>
            ) : null}
          </div>
        </div>
      ) : null}
    </div>
  );
}

type Verdict = api.DatasetFilterCheckOut;

function verdictProblem(v: Verdict): string {
  return v.error || (v.bpf && !v.bpf.ok ? `Capture filter: ${v.bpf.error}` : '') || (v.display && !v.display.ok ? `Display filter: ${v.display.error}` : '');
}

/** The group's filter as tcpdump will get it, checked by the backend (needs the topology saved). */
function useFilterVerdict(recipe: Recipe, group: Group, enabled: boolean): Verdict | null {
  const backendId = useAppStore((s) => s.backendId);
  const [verdict, setVerdict] = useState<Verdict | null>(null);
  const key = JSON.stringify([group.members, group.filter, group.display_filter, recipe.groups.map((g) => [g.id, g.members])]);
  useEffect(() => {
    if (!backendId || !enabled) return;
    let live = true;
    const timer = window.setTimeout(() => {
      api
        .checkDatasetFilters(backendId, {
          recipe: { name: recipe.name || 'Dataset', groups: recipe.groups } as api.DatasetRecipe,
          group: group.id,
          display: group.display_filter || null,
        })
        .then((v) => { if (live) setVerdict(v); })
        .catch(() => { if (live) setVerdict(null); });
    }, 400);
    return () => { live = false; window.clearTimeout(timer); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [backendId, key, enabled]);
  return backendId && enabled ? verdict : null;
}
