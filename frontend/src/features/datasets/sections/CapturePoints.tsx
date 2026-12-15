import { useMemo, useState } from 'react';
import { Cable, Network, Plus, Server, Trash2 } from 'lucide-react';
import type { DatasetPoint, DatasetRecipe, DatasetTarget } from '@/types/topology';
import { generateId } from '@/lib/ids';
import { cn } from '@/lib/cn';
import { CommitInput } from '@/shell/inspector/CommitInput';
import { useDeployedInterfaces } from '@/features/deployment/useDeployedInterfaces';
import { Button, Combobox, IconButton, Input, Popover, PopoverContent, PopoverTrigger, Select, Switch, Tooltip, type SelectOption } from '@/ui';
import { pointProblem, type RecipeContext } from '../model';
import type { LinkChoice } from '../useLinkChoices';

type Kind = DatasetTarget['kind'];

const KIND_OPTIONS: SelectOption<Kind>[] = [
  { value: 'link', label: 'A link' },
  { value: 'node', label: 'A device (all its interfaces)' },
  { value: 'interface', label: 'One interface of a device' },
];

/** ① Where the recording captures: links, devices or single interfaces, each with an optional filter. */
export function CapturePoints({ recipe, ctx, links, edit }: {
  recipe: DatasetRecipe;
  ctx: RecipeContext;
  links: LinkChoice[];
  edit: (change: (r: DatasetRecipe) => void) => void;
}) {
  const name = (id: string) => ctx.nodes.get(id)?.name ?? id;
  const describe = (t: DatasetTarget): { icon: React.ReactNode; text: string } => {
    if (t.kind === 'link') {
      const l = links.find((x) => x.id === t.connection_id);
      return { icon: <Network />, text: l ? `${name(l.from)} ↔ ${name(l.to)}` : 'A removed link' };
    }
    if (t.kind === 'node') return { icon: <Server />, text: `${name(t.node_id)} · all interfaces` };
    return { icon: <Cable />, text: `${name(t.node_id)} · ${t.interface}` };
  };

  return (
    <div className="space-y-1.5">
      {recipe.points.length === 0 ? (
        <p className="text-2xs text-fg-muted">
          Pick where packets are recorded. One vantage point (the switch an IDS would watch) often makes the cleanest dataset; each point gives its own flows.
        </p>
      ) : null}
      {recipe.points.map((p, i) => {
        const { icon, text } = describe(p.target);
        const problem = pointProblem(p, ctx);
        const set = (patch: Partial<DatasetPoint>) => edit((r) => { Object.assign(r.points[i], patch); });
        return (
          <div key={p.id} className="group/pt rounded-md border border-border bg-surface px-2 py-1.5">
            <div className="flex items-center gap-1.5">
              <span className="shrink-0 text-fg-muted [&_svg]:size-3.5">{icon}</span>
              <span className={cn('min-w-0 flex-1 truncate text-xs font-medium', problem ? 'text-warning' : 'text-fg')} title={problem ?? text}>{text}</span>
              <Tooltip content="Keep only the first 128 bytes of each packet (headers): smaller pcaps, same flows">
                <label className="flex shrink-0 cursor-default items-center gap-1 text-2xs text-fg-muted">
                  <Switch checked={!!p.headersOnly} onCheckedChange={(headersOnly) => set({ headersOnly })} aria-label="Headers only" className="scale-75" />
                  Headers
                </label>
              </Tooltip>
              <IconButton label="Remove capture point" size="icon-xs" className="opacity-60 group-hover/pt:opacity-100" onClick={() => edit((r) => { r.points.splice(i, 1); })}><Trash2 /></IconButton>
            </div>
            <div className="mt-1">
              <CommitInput className="h-6 font-mono text-2xs" value={p.filter ?? ''} onCommit={(filter) => set({ filter })} placeholder="filter (optional), e.g. tcp port 2404 or not port 22" aria-label="Capture filter" spellCheck={false} />
            </div>
          </div>
        );
      })}
      <AddPoint ctx={ctx} links={links} onAdd={(target) => edit((r) => { r.points.push({ id: generateId('pt'), target, filter: '' }); })} />
    </div>
  );
}

function AddPoint({ ctx, links, onAdd }: { ctx: RecipeContext; links: LinkChoice[]; onAdd: (t: DatasetTarget) => void }) {
  const [open, setOpen] = useState(false);
  const [kind, setKind] = useState<Kind>('link');
  const [link, setLink] = useState<string | undefined>();
  const [node, setNode] = useState<string | undefined>();
  const [iface, setIface] = useState('');
  const deployed = useDeployedInterfaces();
  const name = (id: string) => ctx.nodes.get(id)?.name ?? id;
  const nodeOptions = useMemo(() => [...ctx.nodes.values()].map((n) => ({ value: n.id, label: n.ip ? `${n.name} · ${n.ip}` : n.name })), [ctx.nodes]);
  const linkOptions = useMemo(() => links.map((l) => ({ value: l.id, label: `${name(l.from)} ↔ ${name(l.to)}` })), [links, ctx.nodes]); // eslint-disable-line react-hooks/exhaustive-deps
  const ifaces = node ? deployed?.nodes[node] ?? [] : [];

  const ready = kind === 'link' ? !!link : kind === 'node' ? !!node : !!node && /^eth\d{1,3}$/.test(iface || ifaces[0]?.name || '');
  const add = () => {
    if (!ready) return;
    if (kind === 'link' && link) onAdd({ kind: 'link', connection_id: link, endpoint: null });
    else if (kind === 'node' && node) onAdd({ kind: 'node', node_id: node });
    else if (node) onAdd({ kind: 'interface', node_id: node, interface: iface || ifaces[0]?.name || 'eth0' });
    setOpen(false);
    setLink(undefined);
    setNode(undefined);
    setIface('');
  };

  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <Button size="xs" variant="outline"><Plus /> Capture point</Button>
      </PopoverTrigger>
      <PopoverContent className="w-72 space-y-2 p-3">
        <Select size="sm" value={kind} onValueChange={setKind} options={KIND_OPTIONS} aria-label="What to capture" />
        {kind === 'link' ? (
          <Combobox value={link} onValueChange={setLink} options={linkOptions} placeholder="Pick a link…" searchPlaceholder="Search links" emptyText="No links" />
        ) : (
          <Combobox value={node} onValueChange={(v) => { setNode(v); setIface(''); }} options={nodeOptions} placeholder="Pick a device…" searchPlaceholder="Search devices" emptyText="No devices" />
        )}
        {kind === 'interface' && node ? (
          ifaces.length ? (
            <Select
              size="sm"
              value={iface || ifaces[0].name}
              onValueChange={setIface}
              options={ifaces.map((x) => ({ value: x.name, label: `${x.name}${x.peer_node_id ? ` ↔ ${name(x.peer_node_id)}` : ''}${x.ip ? ` · ${x.ip}` : ''}` }))}
              aria-label="Interface"
            />
          ) : (
            <Input className="h-7 font-mono text-xs" value={iface} onChange={(e) => setIface(e.target.value.trim())} placeholder="eth0" aria-label="Interface" />
          )
        ) : null}
        <p className="text-2xs text-fg-subtle">
          {kind === 'link' ? 'Captures from one end of the link: everything on it.' : kind === 'node' ? 'One capture per interface: a router sees forwarded packets on each side.' : deployed ? '' : 'Interfaces are listed once the lab is deployed.'}
        </p>
        <div className="flex justify-end">
          <Button size="xs" variant="primary" disabled={!ready} onClick={add}>Add</Button>
        </div>
      </PopoverContent>
    </Popover>
  );
}
