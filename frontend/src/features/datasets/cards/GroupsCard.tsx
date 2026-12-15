import { useEffect, useMemo, useState } from 'react';
import {
  Boxes, Building2, Cable, Check, ChevronDown, ChevronRight, Copy, Ellipsis, Layers, MousePointerSquareDashed, Network, Plus, Server, Shapes, Trash2, X,
} from 'lucide-react';
import * as api from '@/api/client';
import { useAppStore } from '@/store';
import { useAppShallow } from '@/store/selectors';
import { cn } from '@/lib/cn';
import { PURDUE_LEVELS } from '@/lib/purdue';
import { displayNameFor, labelFor, typeOptions } from '@/catalog/catalog';
import { CommitInput } from '@/shell/inspector/CommitInput';
import {
  Button, Command, CommandEmpty, CommandGroup, CommandInput, CommandItem, CommandList, DropdownMenu, DropdownMenuContent, DropdownMenuItem,
  DropdownMenuSeparator, DropdownMenuTrigger, IconButton, MultiSelect, Popover, PopoverContent, PopoverTrigger,
} from '@/ui';
import { generateId } from '@/lib/ids';
import type { DatasetPeer, DatasetProtocol } from '@/types/topology';
import {
  PROTOCOLS, addSelection, filterSummary, groupColor, memberChips, namesOf, newGroup,
  type Device, type Filter, type Group, type Members, type Names,
} from '../groups';
import type { GroupView, Recipe, RecipeContext } from '../model';
import type { LinkChoice } from '../useLinkChoices';
import { Card, Segmented } from '../parts';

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
  const setActive = (id: string | null) => useAppStore.getState().setActiveGroup(id);
  const names = useMemo(() => namesOf(ctx.topology, recipe.groups), [ctx.topology, recipe.groups]);
  const points = views.reduce((n, v) => n + v.points.length, 0);

  const add = () => {
    const g = newGroup(`Group ${recipe.groups.length + 1}`);
    if (selection.nodeIds.length || selection.edgeIds.length) addSelection(g.members, selection, ctx.topology, ctx.connections);
    edit((r) => { r.groups.push(g); });
    setActive(g.id);
  };

  return (
    <Card
      title="Capture groups"
      hint={recipe.groups.length ? `${points.toLocaleString()} capture point${points === 1 ? '' : 's'}` : undefined}
      problem={problem}
      action={<Button size="xs" variant="ghost" onClick={add}><Plus /> Group</Button>}
    >
      {views.length ? (
        <ul className="space-y-1.5">
          {views.map((v, i) => (
            <GroupItem
              key={v.group.id}
              view={v}
              color={groupColor(recipe.groups, v.group.id)}
              open={activeGroupId === v.group.id}
              onToggle={() => setActive(activeGroupId === v.group.id ? null : v.group.id)}
              recipe={recipe}
              ctx={ctx}
              links={links}
              names={names}
              edit={(change) => edit((r) => { change(r.groups[i]); })}
              onRemove={() => { if (activeGroupId === v.group.id) setActive(null); edit((r) => { r.groups.splice(i, 1); }); }}
              onDuplicate={() => edit((r) => { r.groups.splice(i + 1, 0, { ...structuredClone(v.group), id: generateId('grp'), name: `${v.group.name} copy` }); })}
            />
          ))}
        </ul>
      ) : (
        <p className="text-2xs text-fg-subtle">None. Select devices on the canvas, then add a group.</p>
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
  const flt = filterSummary(g.filter, names);
  const summary = [
    `${members.length.toLocaleString()} device${members.length === 1 ? '' : 's'}`,
    g.listen === 'edge' ? 'group edge' : 'each device',
    flt,
    g.headers_only ? 'headers' : '',
  ].filter(Boolean).join(' · ');
  return (
    <li className={cn('group/grp rounded-md border bg-surface', open ? 'border-border-strong' : problem ? 'border-warning/50' : 'border-border')}>
      <div className="flex min-w-0 items-center gap-1.5 py-1 pl-2 pr-1 text-xs">
        <button type="button" onClick={onToggle} aria-expanded={open} className="flex min-w-0 flex-1 items-center gap-1.5 text-left outline-none focus-visible:ring-2 focus-visible:ring-accent/40">
          {open ? <ChevronDown className="size-3.5 shrink-0 text-fg-subtle" /> : <ChevronRight className="size-3.5 shrink-0 text-fg-subtle" />}
          <span className="size-2.5 shrink-0 rounded-full" style={{ background: color }} aria-hidden />
          <span className="min-w-0 shrink truncate font-medium text-fg">{g.name}</span>
          <span className="min-w-0 flex-1 truncate text-2xs text-fg-muted">{summary}</span>
          <span className="shrink-0 text-2xs tabular-nums text-fg-subtle" title="Capture points">{points.length}</span>
        </button>
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <IconButton label="Group actions" size="icon-xs" className="opacity-60 group-hover/grp:opacity-100"><Ellipsis /></IconButton>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end">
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

function Field({ label, children, className: cls }: { label: string; children: React.ReactNode; className?: string }) {
  return (
    <div className={cn('flex items-start gap-2', cls)}>
      <span className="w-14 shrink-0 pt-1 text-2xs text-fg-muted">{label}</span>
      <div className="min-w-0 flex-1 space-y-1">{children}</div>
    </div>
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
  const linkName = (id: string) => {
    const l = links.find((x) => x.id === id);
    return l ? `${names.device(l.from)} ↔ ${names.device(l.to)}` : 'removed link';
  };
  const chips = memberChips(g.members, names, linkName);
  const selected = selection.nodeIds.length + selection.edgeIds.length;
  const setMembers = (change: (m: Members) => void) => edit((x) => { change(x.members); });
  const setFilter = (change: (f: Filter) => void) => edit((x) => { change(x.filter); });

  return (
    <div className="space-y-2 border-t border-border/70 px-2 pb-2 pt-2">
      <Field label="Name">
        <CommitInput className="h-6 text-xs" value={g.name} onCommit={(name) => edit((x) => { x.name = name; })} validate={(v) => (v.trim() ? null : 'Name required')} aria-label="Group name" />
      </Field>

      <Field label="Devices">
        {chips.length ? (
          <div className="flex flex-wrap gap-1">
            {chips.map((c) => (
              <Chip key={`${c.key}:${c.value}`} kind={c.kind} text={c.text} onRemove={() => setMembers((m) => { (m[c.key] as (string | number)[]).splice((m[c.key] as (string | number)[]).indexOf(c.value), 1); })} />
            ))}
          </div>
        ) : null}
        <div className="flex flex-wrap items-center gap-1">
          <MemberPicker members={g.members} ctx={ctx} links={links} names={names} onChange={setMembers} />
          {selected ? (
            <Button
              size="xs"
              variant="outline"
              onClick={() => setMembers((m) => { addSelection(m, selection, ctx.topology, ctx.connections); })}
              title="Add what is selected on the canvas (devices, subnet and site cards, links)"
            >
              <MousePointerSquareDashed /> Add selection ({selected})
            </Button>
          ) : (
            <span className="text-2xs text-fg-subtle">or select on the canvas</span>
          )}
        </div>
        <div className="flex flex-wrap items-center gap-1.5 text-2xs text-fg-muted">
          <span>Only</span>
          <MultiSelect
            size="sm"
            className="h-6 min-w-0 flex-1"
            value={g.members.only_types}
            onValueChange={(v) => setMembers((m) => { m.only_types = v; })}
            options={typeOptions.map((o) => ({ value: o.value, label: o.label }))}
            placeholder="Any type"
            aria-label="Only these types"
          />
        </div>
        <MemberList members={members} devices={ctx.devices} excluded={g.members.exclude} names={names} onExclude={(id) => setMembers((m) => { if (!m.exclude.includes(id)) m.exclude.push(id); m.nodes = m.nodes.filter((x) => x !== id); })} onInclude={(id) => setMembers((m) => { m.exclude = m.exclude.filter((x) => x !== id); })} />
      </Field>

      <Field label="Listen at">
        <Segmented
          label="Listen at"
          value={g.listen}
          onChange={(listen) => edit((x) => { x.listen = listen; })}
          options={[
            { value: 'devices', label: 'Each device', title: 'Every link a member is on, captured once' },
            { value: 'edge', label: 'Group edge', title: 'Only the links where the group meets the rest of the network' },
          ]}
        />
        <p className="text-2xs text-fg-subtle">
          {points.length.toLocaleString()} capture point{points.length === 1 ? '' : 's'} · {g.listen === 'edge' ? 'traffic into and out of the group' : 'everything its devices send and receive'}
        </p>
      </Field>

      <FilterEditor filter={g.filter} groupId={g.id} recipe={recipe} ctx={ctx} onChange={setFilter} />

      <Field label="Display">
        <CommitInput
          className="h-6 font-mono text-xs"
          value={g.display_filter}
          onCommit={(display_filter) => edit((x) => { x.display_filter = display_filter.trim(); })}
          placeholder="Optional, e.g. modbus.func_code == 5"
          aria-label="Display filter"
          spellCheck={false}
        />
        <p className="text-2xs text-fg-subtle">Wireshark syntax, applied when the dataset is built</p>
      </Field>

      <Field label="Packets">
        <Segmented
          label="Packets"
          value={g.headers_only ? 'headers' : 'full'}
          onChange={(v) => edit((x) => { x.headers_only = v === 'headers'; })}
          options={[
            { value: 'full', label: 'Full' },
            { value: 'headers', label: 'Headers only', title: 'The first 128 bytes: smaller files, the same flows' },
          ]}
        />
      </Field>
      {problem ? <p className="text-2xs text-warning">{problem}</p> : <FilterCheck recipe={recipe} group={g} />}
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

function Chip({ kind, text, onRemove }: { kind: string; text: string; onRemove: () => void }) {
  return (
    <span className="inline-flex h-6 max-w-full items-center gap-1 rounded-full border border-border bg-surface-2/60 pl-2 pr-0.5 text-2xs text-fg [&_svg]:size-3 [&_svg]:shrink-0 [&_svg]:text-fg-muted">
      {CHIP_ICON[kind]}
      <span className="truncate">{text}</span>
      <button type="button" aria-label={`Remove ${text}`} onClick={onRemove} className="rounded-full p-0.5 text-fg-subtle outline-none hover:text-fg focus-visible:text-fg">
        <X className="size-3" />
      </button>
    </span>
  );
}

/** One search over subnets, sites, types, Purdue levels, devices and links. */
function MemberPicker({ members: m, ctx, links, names, onChange }: {
  members: Members;
  ctx: RecipeContext;
  links: LinkChoice[];
  names: Names;
  onChange: (change: (m: Members) => void) => void;
}) {
  const [open, setOpen] = useState(false);
  const t = ctx.topology;
  const subnets = t.sites.flatMap((s) => s.subnets.map((x) => ({ id: x.id, name: x.name, cidr: x.cidr, site: s.name })));
  const types = [...new Set(ctx.devices.map((d) => d.type))].sort();
  const count = (pred: (d: Device) => boolean) => ctx.devices.filter(pred).length;
  const toggle = <K extends keyof Members>(key: K, value: Members[K][number]) =>
    onChange((x) => {
      const list = x[key] as Members[K][number][];
      const at = list.indexOf(value);
      if (at >= 0) list.splice(at, 1);
      else list.push(value);
    });
  const mark = (on: boolean) => <Check className={cn('ml-auto size-3.5 text-accent', on ? 'opacity-100' : 'opacity-0')} />;
  return (
    <Popover open={open} onOpenChange={setOpen} modal>
      <PopoverTrigger asChild>
        <Button size="xs" variant="outline"><Plus /> Add</Button>
      </PopoverTrigger>
      <PopoverContent className="w-80 p-0" align="start">
        <Command>
          <CommandInput placeholder="Search subnets, types, devices…" autoFocus />
          <CommandList className="max-h-80">
            <CommandEmpty>No matches</CommandEmpty>
            {subnets.length ? (
              <CommandGroup heading="Subnets">
                {subnets.map((s) => (
                  <CommandItem key={s.id} value={`subnet ${s.name} ${s.cidr} ${s.site} ${s.id}`} onSelect={() => toggle('subnets', s.id)}>
                    <Network className="size-3.5 text-fg-muted" /> {s.name}
                    <span className="font-mono text-2xs text-fg-subtle">{s.cidr}</span>
                    <span className="text-2xs text-fg-subtle">{count((d) => d.subnets.includes(s.id))}</span>
                    {mark(m.subnets.includes(s.id))}
                  </CommandItem>
                ))}
              </CommandGroup>
            ) : null}
            {t.sites.length > 1 ? (
              <CommandGroup heading="Sites">
                {t.sites.map((s) => (
                  <CommandItem key={s.id} value={`site ${s.name} ${s.id}`} onSelect={() => toggle('sites', s.id)}>
                    <Building2 className="size-3.5 text-fg-muted" /> {s.name}
                    <span className="text-2xs text-fg-subtle">{count((d) => d.site === s.id)}</span>
                    {mark(m.sites.includes(s.id))}
                  </CommandItem>
                ))}
              </CommandGroup>
            ) : null}
            <CommandGroup heading="Device types">
              {types.map((ty) => (
                <CommandItem key={ty} value={`type ${ty} ${labelFor(ty)}`} onSelect={() => toggle('types', ty)}>
                  <Shapes className="size-3.5 text-fg-muted" /> {displayNameFor(ty)}
                  <span className="text-2xs text-fg-subtle">{count((d) => d.type === ty)}</span>
                  {mark(m.types.includes(ty))}
                </CommandItem>
              ))}
            </CommandGroup>
            <CommandGroup heading="Purdue levels">
              {PURDUE_LEVELS.map((lv) => (
                <CommandItem key={lv.level} value={`purdue level ${lv.label} ${lv.name} ${lv.zone}`} onSelect={() => toggle('purdue_levels', lv.level)}>
                  <Layers className="size-3.5 text-fg-muted" /> {lv.label}
                  <span className="truncate text-2xs text-fg-subtle">{lv.name}</span>
                  {mark(m.purdue_levels.includes(lv.level))}
                </CommandItem>
              ))}
            </CommandGroup>
            <CommandGroup heading="Devices">
              {ctx.devices.map((d) => (
                <CommandItem key={d.id} value={`device ${d.name} ${d.ip} ${d.type} ${d.id}`} onSelect={() => toggle('nodes', d.id)}>
                  <Server className="size-3.5 text-fg-muted" /> {d.name}
                  <span className="font-mono text-2xs text-fg-subtle">{d.ip}</span>
                  {mark(m.nodes.includes(d.id))}
                </CommandItem>
              ))}
            </CommandGroup>
            {links.length ? (
              <CommandGroup heading="Links">
                {links.map((l) => (
                  <CommandItem key={l.id} value={`link ${names.device(l.from)} ${names.device(l.to)} ${l.id}`} onSelect={() => toggle('links', l.id)}>
                    <Cable className="size-3.5 text-fg-muted" /> {names.device(l.from)} ↔ {names.device(l.to)}
                    {mark(m.links.includes(l.id))}
                  </CommandItem>
                ))}
              </CommandGroup>
            ) : null}
          </CommandList>
        </Command>
      </PopoverContent>
    </Popover>
  );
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
      <button type="button" className="flex items-center gap-1 text-fg-muted hover:text-fg" onClick={() => setOpen((o) => !o)} aria-expanded={open}>
        {open ? <ChevronDown className="size-3" /> : <ChevronRight className="size-3" />}
        <Boxes className="size-3" /> {members.length.toLocaleString()} device{members.length === 1 ? '' : 's'}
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
                  {excluded.map((id) => <Chip key={id} kind="device" text={names.device(id)} onRemove={() => onInclude(id)} />)}
                </div>
              </div>
            ) : null}
          </div>
        </div>
      ) : null}
    </div>
  );
}

/** What the group keeps: protocols, peers, ports, direction, raw text. */
function FilterEditor({ filter: f, groupId, recipe, ctx, onChange }: {
  filter: Filter;
  groupId: string;
  recipe: Recipe;
  ctx: RecipeContext;
  onChange: (change: (f: Filter) => void) => void;
}) {
  const [advanced, setAdvanced] = useState(!!f.raw);
  const peerKey = (p: DatasetPeer) => `${p.kind}:${p.id}`;
  const peerOptions = [
    ...recipe.groups.filter((g) => g.id !== groupId).map((g) => ({ value: `group:${g.id}`, label: g.name, group: 'Groups' })),
    ...ctx.topology.sites.flatMap((s) => s.subnets.map((x) => ({ value: `subnet:${x.id}`, label: `${x.name} · ${x.cidr}`, group: 'Subnets' }))),
    ...(ctx.topology.sites.length > 1 ? ctx.topology.sites.map((s) => ({ value: `site:${s.id}`, label: s.name, group: 'Sites' })) : []),
    ...ctx.devices.filter((d) => d.ip).map((d) => ({ value: `node:${d.id}`, label: `${d.name} · ${d.ip}`, group: 'Devices' })),
  ];
  const toggleProtocol = (k: DatasetProtocol) => onChange((x) => { x.protocols = x.protocols.includes(k) ? x.protocols.filter((p) => p !== k) : [...x.protocols, k]; });
  const groupsOf = ['Transport', 'IT', 'ICS', 'Network'] as const;
  return (
    <>
      <Field label="Keep">
        <Segmented
          label="Keep"
          value={f.mode}
          onChange={(mode) => onChange((x) => { x.mode = mode; })}
          options={[
            { value: 'all', label: 'All traffic' },
            { value: 'only', label: 'Only' },
            { value: 'except', label: 'All except' },
          ]}
        />
        {f.mode !== 'all' ? (
          <div className="space-y-1">
            {groupsOf.map((grp) => (
              <div key={grp} className="flex flex-wrap gap-1">
                {PROTOCOLS.filter((p) => p.group === grp).map((p) => {
                  const on = f.protocols.includes(p.key);
                  return (
                    <button
                      key={p.key}
                      type="button"
                      aria-pressed={on}
                      title={p.hint}
                      onClick={() => toggleProtocol(p.key)}
                      className={cn(
                        'h-5 rounded-full border px-1.5 text-[10px] font-medium outline-none focus-visible:ring-2 focus-visible:ring-accent/40',
                        on ? 'border-accent bg-accent/15 text-fg' : 'border-border text-fg-muted hover:text-fg',
                      )}
                    >
                      {p.label}
                    </button>
                  );
                })}
              </div>
            ))}
          </div>
        ) : null}
      </Field>
      <Field label="With">
        <MultiSelect
          size="sm"
          className="h-6 w-full"
          value={f.peers.map(peerKey)}
          onValueChange={(v) => onChange((x) => { x.peers = v.map((s) => { const [kind, ...rest] = s.split(':'); return { kind: kind as DatasetPeer['kind'], id: rest.join(':') }; }); })}
          options={peerOptions}
          placeholder="Anyone"
          searchPlaceholder="Groups, subnets, devices…"
          aria-label="Traffic to or from"
        />
      </Field>
      <Field label="Ports">
        <CommitInput
          className="h-6 font-mono text-xs"
          value={f.ports.join(', ')}
          onCommit={(v) => onChange((x) => { x.ports = v.split(/[\s,]+/).map((p) => p.trim()).filter(Boolean); })}
          validate={(v) => (v.split(/[\s,]+/).filter(Boolean).every((p) => /^\d{1,5}(-\d{1,5})?$/.test(p)) ? null : 'Ports like 502, 8000-8100')}
          placeholder="Any, e.g. 502, 8000-8100"
          aria-label="Ports"
        />
      </Field>
      <Field label="Direction">
        <Segmented
          label="Direction"
          value={f.direction}
          onChange={(direction) => onChange((x) => { x.direction = direction; })}
          options={[
            { value: 'both', label: 'Both' },
            { value: 'in', label: 'In', title: 'Only what each capture point receives (at the edge: into the group)' },
            { value: 'out', label: 'Out', title: 'Only what each capture point sends (at the edge: out of the group)' },
          ]}
        />
      </Field>
      {advanced ? (
        <Field label="Custom">
          <CommitInput className="h-6 font-mono text-xs" value={f.raw} onCommit={(raw) => onChange((x) => { x.raw = raw.trim(); })} placeholder="tcpdump syntax, e.g. not host 10.0.0.9" aria-label="Custom capture filter" spellCheck={false} />
        </Field>
      ) : (
        <button type="button" className="ml-16 text-2xs text-accent hover:underline" onClick={() => setAdvanced(true)}>Custom capture filter</button>
      )}
    </>
  );
}

interface Verdict { compiled?: string | null; direction?: string | null; error?: string; bpf?: { ok: boolean; checked: boolean; error: string } | null; display?: { ok: boolean; checked: boolean; error: string } | null }

/** The group's filter as tcpdump will get it, checked by the backend (needs the topology saved). */
function FilterCheck({ recipe, group }: { recipe: Recipe; group: Group }) {
  const backendId = useAppStore((s) => s.backendId);
  const [verdict, setVerdict] = useState<Verdict | null>(null);
  const key = JSON.stringify([group.members, group.filter, group.display_filter, recipe.groups.map((g) => [g.id, g.members])]);
  useEffect(() => {
    if (!backendId) return;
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
  }, [backendId, key]);
  if (!backendId || !verdict) return null;
  const bad = verdict.error || (verdict.bpf && !verdict.bpf.ok ? verdict.bpf.error : '') || (verdict.display && !verdict.display.ok ? `Display filter: ${verdict.display.error}` : '');
  return (
    <div className={cn('rounded-md border px-2 py-1 text-2xs', bad ? 'border-warning/50 text-warning' : 'border-border text-fg-muted')} aria-live="polite">
      {bad ? (
        <span>{bad}</span>
      ) : (
        <>
          <span className="text-fg-subtle">tcpdump </span>
          <code className="break-all font-mono text-fg">{verdict.compiled || '(everything)'}</code>
          {verdict.direction ? <span className="text-fg-subtle"> · {verdict.direction} only</span> : null}
          {verdict.display && !verdict.display.checked && group.display_filter ? <span className="block text-fg-subtle">Display filter not checked here (no tshark)</span> : null}
        </>
      )}
    </div>
  );
}
