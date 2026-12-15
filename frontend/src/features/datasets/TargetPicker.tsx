import { useState } from 'react';
import { Boxes, Check, Network, Plus, Server, X } from 'lucide-react';
import { cn } from '@/lib/cn';
import { Button, Command, CommandEmpty, CommandGroup, CommandInput, CommandItem, CommandList, Popover, PopoverContent, PopoverTrigger } from '@/ui';
import { groupColor, type Group } from './groups';
import type { RecipeContext, Targets } from './model';

/** One picked thing, removable. */
export function Chip({ icon, text, color, onRemove }: { icon?: React.ReactNode; text: string; color?: string; onRemove: () => void }) {
  return (
    <span className="inline-flex h-6 max-w-full items-center gap-1 rounded-full border border-border bg-surface-2/60 pl-2 pr-0.5 text-2xs text-fg [&_svg]:size-3 [&_svg]:shrink-0 [&_svg]:text-fg-muted">
      {color ? <span className="size-2 shrink-0 rounded-full" style={{ background: color }} aria-hidden /> : icon}
      <span className="truncate">{text}</span>
      <button type="button" aria-label={`Remove ${text}`} onClick={onRemove} className="rounded-full p-0.5 text-fg-subtle outline-none hover:text-fg focus-visible:text-fg">
        <X className="size-3" />
      </button>
    </span>
  );
}

export interface PickChip { key: string; text: string; icon?: React.ReactNode; color?: string; onRemove: () => void }
export interface PickOption { key: string; label: React.ReactNode; search: string; detail?: React.ReactNode; icon?: React.ReactNode; on: boolean; onSelect: () => void }
export interface PickSection { heading: string; options: PickOption[] }

/** Chips in a row with an Add button: Add opens a search over the sections;
 *  picking toggles an option and keeps the list open for more. */
export function ChipPicker({ chips, sections, ariaLabel, addLabel = 'Add', searchPlaceholder = 'Search…', emptyText, fromText, after, className: cls }: {
  chips: PickChip[];
  sections: PickSection[];
  ariaLabel: string;
  addLabel?: string;
  searchPlaceholder?: string;
  /** Shown in the row while nothing is picked (e.g. "Any device"). */
  emptyText?: string;
  /** An option made from what was typed (e.g. a port number), listed first. */
  fromText?: (text: string) => PickOption | null;
  /** More controls at the end of the row. */
  after?: React.ReactNode;
  className?: string;
}) {
  const [open, setOpen] = useState(false);
  const [text, setText] = useState('');
  const typed = fromText ? fromText(text) : null;
  const mark = (on: boolean) => <Check className={cn('ml-auto !size-3.5 !text-accent', on ? 'opacity-100' : 'opacity-0')} />;
  return (
    <div className={cn('flex min-w-0 flex-wrap items-center gap-1', cls)} role="group" aria-label={ariaLabel}>
      {chips.map((c) => <Chip key={c.key} icon={c.icon} text={c.text} color={c.color} onRemove={c.onRemove} />)}
      {!chips.length && emptyText ? <span className="px-0.5 text-2xs text-fg-subtle">{emptyText}</span> : null}
      <Popover open={open} onOpenChange={(o) => { setOpen(o); if (!o) setText(''); }} modal>
        <PopoverTrigger asChild>
          <Button size="xs" variant="ghost" className="h-6 px-1.5 text-fg-muted" aria-label={`${addLabel}: ${ariaLabel}`}><Plus /> {addLabel}</Button>
        </PopoverTrigger>
        <PopoverContent className="w-80 p-0" align="start">
          <Command>
            <CommandInput placeholder={searchPlaceholder} value={text} onValueChange={setText} autoFocus />
            <CommandList className="max-h-80">
              {typed ? null : <CommandEmpty>No matches</CommandEmpty>}
              {typed ? (
                <CommandGroup forceMount>
                  <CommandItem key={typed.key} value={`typed ${text}`} onSelect={() => { typed.onSelect(); setText(''); }} forceMount>
                    {typed.icon}
                    <span className="truncate">{typed.label}</span>
                    {mark(typed.on)}
                  </CommandItem>
                </CommandGroup>
              ) : null}
              {sections.filter((s) => s.options.length).map((s) => (
                <CommandGroup key={s.heading} heading={s.heading}>
                  {s.options.map((o) => (
                    <CommandItem key={o.key} value={`${s.heading} ${o.search} ${o.key}`} onSelect={o.onSelect}>
                      {o.icon}
                      <span className="truncate">{o.label}</span>
                      {o.detail ? <span className="shrink-0 truncate font-mono text-2xs text-fg-subtle">{o.detail}</span> : null}
                      {mark(o.on)}
                    </CommandItem>
                  ))}
                </CommandGroup>
              ))}
            </CommandList>
          </Command>
        </PopoverContent>
      </Popover>
      {after}
    </div>
  );
}

function toggle(list: readonly string[], value: string): string[] {
  return list.includes(value) ? list.filter((x) => x !== value) : [...list, value];
}

/** Devices, capture groups and subnets as a target set. */
export function TargetPicker({ value, onChange, groups, ctx, ariaLabel, emptyText = 'None', addLabel = 'Add', kinds = ['groups', 'subnets', 'nodes'], className }: {
  value: Targets;
  onChange: (t: Targets) => void;
  groups: readonly Group[];
  ctx: Pick<RecipeContext, 'topology' | 'devices'>;
  ariaLabel: string;
  emptyText?: string;
  addLabel?: string;
  kinds?: readonly ('groups' | 'subnets' | 'nodes')[];
  className?: string;
}) {
  const set = (key: keyof Targets, id: string) => onChange({ ...value, [key]: toggle(value[key], id) });
  const subnets = ctx.topology.sites.flatMap((s) => s.subnets.map((x) => ({ id: x.id, name: x.name, cidr: x.cidr, site: s.name })));
  const subnetName = new Map(subnets.map((x) => [x.id, x.name]));
  const deviceName = new Map(ctx.devices.map((d) => [d.id, d.name]));
  const chips: PickChip[] = [
    ...value.groups.map((id) => ({ key: `g:${id}`, text: groups.find((g) => g.id === id)?.name ?? 'removed group', color: groupColor(groups, id), onRemove: () => set('groups', id) })),
    ...value.subnets.map((id) => ({ key: `s:${id}`, text: subnetName.get(id) ?? 'removed subnet', icon: <Network />, onRemove: () => set('subnets', id) })),
    ...value.nodes.map((id) => ({ key: `n:${id}`, text: deviceName.get(id) ?? 'removed device', icon: <Server />, onRemove: () => set('nodes', id) })),
  ];
  const sections: PickSection[] = [];
  if (kinds.includes('groups') && groups.length) {
    sections.push({
      heading: 'Capture groups',
      options: groups.map((g) => ({
        key: g.id, label: g.name, search: g.name, on: value.groups.includes(g.id), onSelect: () => set('groups', g.id),
        icon: <Boxes style={{ color: groupColor(groups, g.id) }} />,
      })),
    });
  }
  if (kinds.includes('subnets')) {
    sections.push({
      heading: 'Subnets',
      options: subnets.map((x) => ({
        key: x.id, label: x.name, detail: x.cidr, search: `${x.name} ${x.cidr} ${x.site}`, icon: <Network />,
        on: value.subnets.includes(x.id), onSelect: () => set('subnets', x.id),
      })),
    });
  }
  if (kinds.includes('nodes')) {
    sections.push({
      heading: 'Devices',
      options: ctx.devices.map((d) => ({
        key: d.id, label: d.name, detail: d.ip, search: `${d.name} ${d.ip} ${d.type}`, icon: <Server />,
        on: value.nodes.includes(d.id), onSelect: () => set('nodes', d.id),
      })),
    });
  }
  return (
    <ChipPicker
      chips={chips}
      sections={sections}
      ariaLabel={ariaLabel}
      addLabel={addLabel}
      emptyText={emptyText}
      searchPlaceholder={kinds.includes('groups') && groups.length ? 'Search groups, subnets, devices…' : 'Search subnets, devices…'}
      className={className}
    />
  );
}
