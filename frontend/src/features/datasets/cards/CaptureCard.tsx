import { useMemo, useState } from 'react';
import { Cable, Network, Plus, Server, X } from 'lucide-react';
import { generateId } from '@/lib/ids';
import { cn } from '@/lib/cn';
import { CommitInput } from '@/shell/inspector/CommitInput';
import { Button, Command, CommandEmpty, CommandGroup, CommandInput, CommandItem, CommandList, Popover, PopoverContent, PopoverTrigger, Switch } from '@/ui';
import type { Capture, Recipe, RecipeContext } from '../model';
import type { LinkChoice } from '../useLinkChoices';
import { Card } from '../parts';

/** Where packets are recorded: links and devices, as chips. */
export function CaptureCard({ recipe, ctx, links, edit, problem }: {
  recipe: Recipe;
  ctx: RecipeContext;
  links: LinkChoice[];
  edit: (change: (r: Recipe) => void) => void;
  problem?: boolean;
}) {
  const name = (id: string) => ctx.nodes.get(id)?.name ?? id;
  const describe = (c: Capture): { icon: React.ReactNode; text: string; gone: boolean } => {
    const t = c.target;
    if (t.kind === 'link') {
      const l = links.find((x) => x.id === t.connection_id);
      return { icon: <Network />, text: l ? `${name(l.from)} ↔ ${name(l.to)}` : 'a removed link', gone: !l };
    }
    const gone = !ctx.nodes.has(t.node_id);
    return t.kind === 'node'
      ? { icon: <Server />, text: name(t.node_id), gone }
      : { icon: <Cable />, text: `${name(t.node_id)} · ${t.interface}`, gone };
  };
  const taken = new Set(recipe.capture.map((c) => (c.target.kind === 'link' ? `link:${c.target.connection_id}` : `node:${c.target.node_id}`)));

  return (
    <Card
      title="Record at"
      hint={recipe.capture.length ? undefined : 'the links or devices whose packets you want'}
      problem={problem}
      action={<AddCapture ctx={ctx} links={links} taken={taken} onAdd={(target) => edit((r) => { r.capture.push({ id: generateId('pt'), target, filter: '', headers_only: false }); })} />}
    >
      {recipe.capture.length ? (
        <div className="flex flex-wrap gap-1.5">
          {recipe.capture.map((c, i) => {
            const d = describe(c);
            return (
              <CaptureChip
                key={c.id}
                capture={c}
                icon={d.icon}
                text={d.text}
                gone={d.gone}
                onChange={(patch) => edit((r) => { Object.assign(r.capture[i], patch); })}
                onRemove={() => edit((r) => { r.capture.splice(i, 1); })}
              />
            );
          })}
        </div>
      ) : (
        <p className="text-2xs text-fg-muted">Tip: one vantage point, like the link to the switch an IDS would watch, makes the cleanest dataset.</p>
      )}
    </Card>
  );
}

function CaptureChip({ capture, icon, text, gone, onChange, onRemove }: {
  capture: Capture;
  icon: React.ReactNode;
  text: string;
  gone: boolean;
  onChange: (patch: Partial<Capture>) => void;
  onRemove: () => void;
}) {
  const extra = [capture.filter ? 'filtered' : '', capture.headers_only ? 'headers' : ''].filter(Boolean).join(' · ');
  return (
    <Popover>
      <span className={cn('inline-flex h-7 items-center overflow-hidden rounded-full border bg-surface-2/60 text-xs', gone ? 'border-warning/60 text-warning' : 'border-border text-fg')}>
        <PopoverTrigger asChild>
          <button type="button" className="flex h-full min-w-0 items-center gap-1.5 pl-2.5 pr-1.5 outline-none hover:bg-hover focus-visible:bg-hover [&_svg]:size-3.5 [&_svg]:shrink-0 [&_svg]:text-fg-muted" title={gone ? 'Gone from the topology' : 'Filter and options'}>
            {icon}
            <span className="max-w-44 truncate font-medium">{text}</span>
            {extra ? <span className="text-2xs text-fg-subtle">{extra}</span> : null}
          </button>
        </PopoverTrigger>
        <button type="button" aria-label={`Stop recording at ${text}`} onClick={onRemove} className="flex h-full items-center pl-0.5 pr-2 text-fg-subtle outline-none hover:text-fg focus-visible:text-fg">
          <X className="size-3" />
        </button>
      </span>
      <PopoverContent className="w-72 space-y-2.5 p-3">
        <div className="space-y-1">
          <label className="text-2xs font-medium text-fg">Only packets matching (optional)</label>
          <CommitInput className="h-7 font-mono text-xs" value={capture.filter} onCommit={(filter) => onChange({ filter })} placeholder="e.g. tcp port 2404, not port 22" aria-label="Capture filter" spellCheck={false} />
        </div>
        <label className="flex items-center gap-2 text-2xs text-fg">
          <Switch checked={capture.headers_only} onCheckedChange={(headers_only) => onChange({ headers_only })} aria-label="Headers only" />
          Headers only: smaller files, same flows
        </label>
      </PopoverContent>
    </Popover>
  );
}

function AddCapture({ ctx, links, taken, onAdd }: {
  ctx: RecipeContext;
  links: LinkChoice[];
  taken: ReadonlySet<string>;
  onAdd: (target: Capture['target']) => void;
}) {
  const [open, setOpen] = useState(false);
  const name = (id: string) => ctx.nodes.get(id)?.name ?? id;
  const linkItems = useMemo(() => links.filter((l) => !taken.has(`link:${l.id}`)), [links, taken]);
  const nodeItems = useMemo(() => [...ctx.nodes.values()].filter((n) => !taken.has(`node:${n.id}`)), [ctx.nodes, taken]);
  return (
    <Popover open={open} onOpenChange={setOpen} modal>
      <PopoverTrigger asChild>
        <Button size="xs" variant="ghost"><Plus /> Add</Button>
      </PopoverTrigger>
      <PopoverContent className="w-72 p-0" align="end">
        <Command>
          <CommandInput placeholder="Search links and devices" autoFocus />
          <CommandList>
            <CommandEmpty>Nothing left to add</CommandEmpty>
            {linkItems.length ? (
              <CommandGroup heading="A link (everything on it)">
                {linkItems.map((l) => (
                  <CommandItem key={l.id} value={`link ${name(l.from)} ${name(l.to)} ${l.id}`} onSelect={() => { onAdd({ kind: 'link', connection_id: l.id, endpoint: null }); setOpen(false); }}>
                    <Network className="size-3.5 text-fg-muted" /> {name(l.from)} ↔ {name(l.to)}
                  </CommandItem>
                ))}
              </CommandGroup>
            ) : null}
            {nodeItems.length ? (
              <CommandGroup heading="A device (all its interfaces)">
                {nodeItems.map((n) => (
                  <CommandItem key={n.id} value={`device ${n.name} ${n.ip ?? ''} ${n.id}`} onSelect={() => { onAdd({ kind: 'node', node_id: n.id }); setOpen(false); }}>
                    <Server className="size-3.5 text-fg-muted" /> {n.name}
                    {n.ip ? <span className="ml-auto font-mono text-2xs text-fg-subtle">{n.ip}</span> : null}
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
