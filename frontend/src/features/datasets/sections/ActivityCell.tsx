import { useMemo, useState } from 'react';
import {
  ArrowRight, ChevronDown, ChevronRight, ChevronUp, Copy, Ellipsis, Hourglass, ListOrdered, Plus, Repeat, Route, SquareTerminal, Trash2, Waves,
} from 'lucide-react';
import type { DatasetBlock, DatasetBlockKind, DatasetDeclaredFlow, DatasetTiming, Scenario } from '@/types/topology';
import { generateId } from '@/lib/ids';
import { cn } from '@/lib/cn';
import { CommitInput } from '@/shell/inspector/CommitInput';
import { CommitTextarea } from '@/features/tutorials/CommitTextarea';
import {
  Button, DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger, IconButton, MultiSelect, Select, type SelectOption,
} from '@/ui';
import { KINDS, RUN_LABELS, blockProblem, type RecipeContext } from '../model';
import { LabelPicker } from '../parts';

const KIND_ICONS: Record<DatasetBlockKind, React.ReactNode> = {
  command: <SquareTerminal />,
  loop: <Repeat />,
  steps: <ListOrdered />,
  traffic: <Waves />,
  wait: <Hourglass />,
};

const PROTOCOLS: SelectOption<'tcp' | 'udp'>[] = [{ value: 'tcp', label: 'TCP' }, { value: 'udp', label: 'UDP' }];
const FLOW_PROTOCOLS: SelectOption<DatasetDeclaredFlow['protocol']>[] = [
  { value: 'tcp', label: 'TCP' }, { value: 'udp', label: 'UDP' }, { value: 'icmp', label: 'ICMP' }, { value: 'any', label: 'Any' },
];

function seconds(value: string): number | undefined {
  const n = Number(value);
  return value.trim() && Number.isFinite(n) && n >= 0 ? n : undefined;
}

/** One activity block: what runs, when, and the label its traffic gets. */
export function ActivityCell({ block, index, count, first, ctx, nodeOptions, classList, scenarios, edit, onMove, onRemove, onDuplicate }: {
  block: DatasetBlock;
  index: number;
  count: number;
  /** The first block starts the recording's activity (no "previous"). */
  first: boolean;
  ctx: RecipeContext;
  nodeOptions: SelectOption[];
  classList: string;
  scenarios: Scenario[];
  edit: (change: (b: DatasetBlock) => void) => void;
  onMove: (to: number) => void;
  onRemove: () => void;
  onDuplicate: () => void;
}) {
  const problem = blockProblem(block, ctx);
  const runs = KINDS[block.kind].runs;
  const t = block.timing;
  const setTiming = (patch: Partial<DatasetTiming>) => edit((b) => { Object.assign(b.timing, patch); });

  return (
    <article
      aria-label={block.name}
      data-block-id={block.id}
      className={cn(
        'group/cell rounded-md border bg-surface shadow-xs',
        block.label === 'attack' ? 'border-l-2 border-border border-l-danger' : block.label === 'benign' ? 'border-l-2 border-border border-l-success' : 'border-border',
      )}
    >
      <header className="flex items-center gap-1.5 border-b border-border/70 py-1 pl-2 pr-1">
        <span className="shrink-0 text-fg-muted [&_svg]:size-3.5" title={KINDS[block.kind].hint}>{KIND_ICONS[block.kind]}</span>
        <div className="min-w-0 flex-1">
          <CommitInput
            className="h-6 border-transparent bg-transparent px-1 text-xs font-medium hover:border-border focus:bg-surface"
            value={block.name}
            onCommit={(name) => edit((b) => { b.name = name || KINDS[b.kind].label; })}
            aria-label="Block name"
          />
        </div>
        <span className="flex opacity-0 transition-opacity group-focus-within/cell:opacity-100 group-hover/cell:opacity-100">
          <IconButton label="Move up" size="icon-xs" disabled={index === 0} onClick={() => onMove(index - 1)}><ChevronUp /></IconButton>
          <IconButton label="Move down" size="icon-xs" disabled={index === count - 1} onClick={() => onMove(index + 1)}><ChevronDown /></IconButton>
        </span>
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <IconButton label="Block actions" size="icon-xs"><Ellipsis /></IconButton>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end">
            <DropdownMenuItem onSelect={onDuplicate}><Copy /> Duplicate</DropdownMenuItem>
            <DropdownMenuSeparator />
            <DropdownMenuItem variant="danger" onSelect={onRemove}><Trash2 /> Delete block</DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      </header>

      <div className="space-y-2 p-2">
        {/* When */}
        <div className="flex flex-wrap items-center gap-1.5 text-2xs text-fg-muted">
          {first ? (
            <span className="text-fg">At the start</span>
          ) : (
            <Select
              size="sm"
              className="h-6 w-auto text-xs"
              value={t.start}
              onValueChange={(start) => setTiming({ start })}
              options={[{ value: 'after', label: 'After the blocks above' }, { value: 'with', label: 'Together with the block above' }]}
              aria-label="Starts"
            />
          )}
          <span>+</span>
          <input
            type="number"
            min={0}
            step={1}
            className="h-6 w-12 rounded-md border border-border bg-surface px-1 text-right text-xs tabular-nums text-fg outline-none focus:border-accent"
            value={t.offsetS ?? 0}
            onChange={(e) => setTiming({ offsetS: seconds(e.target.value) ?? 0 })}
            aria-label="Offset in seconds"
          />
          <span>s, runs</span>
          <Select
            size="sm"
            className="h-6 w-auto text-xs"
            value={runs.includes(t.run) ? t.run : undefined}
            onValueChange={(run) => setTiming({ run, seconds: run === 'for' ? t.seconds ?? 30 : t.seconds })}
            options={runs.map((r) => ({ value: r, label: RUN_LABELS[r] }))}
            placeholder="pick"
            aria-label="Runs"
          />
          {t.run === 'for' ? (
            <>
              <input
                type="number"
                min={1}
                className="h-6 w-14 rounded-md border border-border bg-surface px-1 text-right text-xs tabular-nums text-fg outline-none focus:border-accent"
                value={t.seconds ?? ''}
                onChange={(e) => setTiming({ seconds: seconds(e.target.value) })}
                aria-label="Seconds"
              />
              <span>s</span>
            </>
          ) : null}
        </div>

        {/* What */}
        <Body block={block} ctx={ctx} nodeOptions={nodeOptions} scenarios={scenarios} edit={edit} />

        {/* Label */}
        <div className="flex flex-wrap items-center gap-1.5">
          <LabelPicker value={block.label} onChange={(label) => edit((b) => { b.label = label; })} />
          {block.label !== 'none' ? (
            <div className="min-w-24 flex-1">
              <CommitInput
                className="h-6 text-xs"
                value={block.className ?? ''}
                onCommit={(c) => edit((b) => { b.className = c; })}
                placeholder={block.label === 'attack' ? 'class, e.g. recon, iec104-control' : 'class, e.g. scada-poll, backup'}
                aria-label="Class"
                list={classList}
                spellCheck={false}
              />
            </div>
          ) : (
            <span className="text-2xs text-fg-subtle">its traffic falls to the rules, else stays unlabeled</span>
          )}
        </div>
        {block.label !== 'none' && block.kind !== 'wait' ? <Attribution block={block} nodeOptions={nodeOptions} edit={edit} /> : null}
        {problem ? <p className="text-2xs text-warning">{problem}</p> : null}
      </div>
    </article>
  );
}

function NodeSelect({ value, nodeOptions, onChange, label, ctx }: { value: string | undefined; nodeOptions: SelectOption[]; onChange: (v: string) => void; label: string; ctx: RecipeContext }) {
  return (
    <Select
      size="sm"
      className="h-6 w-auto min-w-28 max-w-[55%] text-xs"
      value={value && ctx.nodes.has(value) ? value : undefined}
      onValueChange={onChange}
      options={nodeOptions}
      placeholder={value ? 'Node removed' : 'Pick a node'}
      aria-label={label}
    />
  );
}

function Body({ block, ctx, nodeOptions, scenarios, edit }: {
  block: DatasetBlock;
  ctx: RecipeContext;
  nodeOptions: SelectOption[];
  scenarios: Scenario[];
  edit: (change: (b: DatasetBlock) => void) => void;
}) {
  switch (block.kind) {
    case 'command':
    case 'loop':
      return (
        <div className="space-y-1">
          <div className="flex items-center gap-1.5 text-2xs text-fg-muted">
            <span>On</span>
            <NodeSelect value={block.containerId} nodeOptions={nodeOptions} ctx={ctx} label="Node" onChange={(v) => edit((b) => { b.containerId = v; })} />
            {block.kind === 'loop' ? (
              <>
                <span>every</span>
                <input
                  type="number"
                  min={0.1}
                  step={0.5}
                  className="h-6 w-14 rounded-md border border-border bg-surface px-1 text-right text-xs tabular-nums text-fg outline-none focus:border-accent"
                  value={block.everyS ?? 1}
                  onChange={(e) => edit((b) => { b.everyS = seconds(e.target.value) ?? 1; })}
                  aria-label="Pause between runs"
                />
                <span>s</span>
              </>
            ) : null}
          </div>
          <CommitTextarea
            className="px-1.5 py-1 font-mono text-xs"
            value={block.command ?? ''}
            onCommit={(command) => edit((b) => { b.command = command; })}
            placeholder={block.kind === 'loop' ? 'repeated, e.g. curl -s http://10.0.3.50/ >/dev/null' : 'e.g. nmap -sn 10.0.5.0/24'}
            aria-label="Command"
            spellCheck={false}
          />
        </div>
      );
    case 'steps':
      return <StepsBody block={block} ctx={ctx} nodeOptions={nodeOptions} scenarios={scenarios} edit={edit} />;
    case 'traffic':
      return <TrafficBody block={block} ctx={ctx} nodeOptions={nodeOptions} edit={edit} />;
    case 'wait':
      return <p className="text-2xs text-fg-muted">Nothing runs: the lab's own traffic (a baseline) is recorded.</p>;
  }
}

function StepsBody({ block, ctx, nodeOptions, scenarios, edit }: {
  block: DatasetBlock;
  ctx: RecipeContext;
  nodeOptions: SelectOption[];
  scenarios: Scenario[];
  edit: (change: (b: DatasetBlock) => void) => void;
}) {
  const steps = block.steps ?? [];
  const phases = useMemo(
    () => scenarios.flatMap((sc) => sc.phases.map((ph) => ({ value: ph.id, label: `${sc.name} › ${ph.name}`, phase: ph }))),
    [scenarios],
  );
  const load = (phaseId: string) => {
    const hit = phases.find((p) => p.value === phaseId);
    if (!hit) return;
    edit((b) => {
      b.steps = hit.phase.executions.map((x) => ({
        id: generateId('step'),
        containerId: x.containerId,
        command: [x.script, ...(x.args ?? []).map((a) => (/^[\w./:=@%+-]+$/.test(a) ? a : `'${a.replace(/'/g, `'\\''`)}'`))].join(' ').trim(),
      }));
      b.phaseName = hit.phase.name;
      if (!b.name || b.name === 'Steps') b.name = hit.phase.name;
    });
  };
  return (
    <div className="space-y-1">
      {steps.map((s, i) => (
        <div key={s.id} className="group/step flex items-start gap-1">
          <span className="mt-1 w-4 shrink-0 text-right text-2xs tabular-nums text-fg-subtle">{i + 1}</span>
          <div className="min-w-0 flex-1 space-y-0.5">
            <NodeSelect value={s.containerId} nodeOptions={nodeOptions} ctx={ctx} label={`Step ${i + 1} node`} onChange={(v) => edit((b) => { b.steps![i].containerId = v; })} />
            <CommitTextarea
              className="px-1.5 py-1 font-mono text-xs"
              value={s.command}
              onCommit={(command) => edit((b) => { b.steps![i].command = command; })}
              placeholder="command"
              aria-label={`Step ${i + 1} command`}
              spellCheck={false}
            />
          </div>
          <IconButton label="Remove step" size="icon-xs" className="opacity-50 group-hover/step:opacity-100" onClick={() => edit((b) => { b.steps!.splice(i, 1); })}><Trash2 /></IconButton>
        </div>
      ))}
      <div className="flex flex-wrap items-center gap-1.5">
        <Button size="xs" variant="ghost" onClick={() => edit((b) => { (b.steps ??= []).push({ id: generateId('step'), containerId: steps[steps.length - 1]?.containerId ?? '', command: '' }); })}><Plus /> Step</Button>
        {phases.length ? (
          <Select size="sm" className="h-6 w-auto text-xs" value={undefined} onValueChange={load} options={phases.map(({ value, label }) => ({ value, label }))} placeholder="Load a scenario phase…" aria-label="Load a scenario phase" />
        ) : null}
      </div>
    </div>
  );
}

function TrafficBody({ block, ctx, nodeOptions, edit }: {
  block: DatasetBlock;
  ctx: RecipeContext;
  nodeOptions: SelectOption[];
  edit: (change: (b: DatasetBlock) => void) => void;
}) {
  const flows = block.flows ?? [];
  return (
    <div className="space-y-1">
      {flows.map((f, i) => (
        <div key={f.id} className="group/flow flex flex-wrap items-center gap-1">
          <NodeSelect value={f.client} nodeOptions={nodeOptions} ctx={ctx} label="Sender" onChange={(v) => edit((b) => { b.flows![i].client = v; })} />
          <ArrowRight className="size-3 shrink-0 text-fg-subtle" aria-hidden />
          <NodeSelect value={f.server} nodeOptions={nodeOptions} ctx={ctx} label="Receiver" onChange={(v) => edit((b) => { b.flows![i].server = v; })} />
          <Select size="sm" className="h-6 w-16 text-xs" value={f.protocol} onValueChange={(protocol) => edit((b) => { b.flows![i].protocol = protocol; })} options={PROTOCOLS} aria-label="Protocol" />
          <div className="w-16">
            <CommitInput className="h-6 font-mono text-xs" value={f.bitrate ?? ''} onCommit={(bitrate) => edit((b) => { b.flows![i].bitrate = bitrate; })} placeholder={f.protocol === 'udp' ? '1M' : 'max'} aria-label="Rate" />
          </div>
          <IconButton label="Remove flow" size="icon-xs" className="opacity-50 group-hover/flow:opacity-100" onClick={() => edit((b) => { b.flows!.splice(i, 1); })}><Trash2 /></IconButton>
        </div>
      ))}
      <Button size="xs" variant="ghost" onClick={() => edit((b) => { (b.flows ??= []).push({ id: generateId('f'), client: '', server: '', protocol: 'tcp', bitrate: '1M' }); })}><Plus /> Flow</Button>
      <p className="text-2xs text-fg-subtle">iperf3 between the nodes; each connection is labelled exactly (its ports are known).</p>
    </div>
  );
}

/** Which flows are the block's (collapsed until needed). */
function Attribution({ block, nodeOptions, edit }: {
  block: DatasetBlock;
  nodeOptions: SelectOption[];
  edit: (change: (b: DatasetBlock) => void) => void;
}) {
  const att = block.attribution ?? {};
  const customized = !!(att.origins?.length || att.targets?.length || att.ports?.trim() || att.flows?.length || att.scope === 'any');
  const [open, setOpen] = useState(customized);
  const pick = nodeOptions.map((o) => ({ value: o.value, label: String(o.label) }));
  const set = (change: (a: NonNullable<DatasetBlock['attribution']>) => void) => edit((b) => { change((b.attribution ??= {})); });
  const traffic = block.kind === 'traffic';

  return (
    <div className="rounded-md border border-border/70 bg-surface-2/40">
      <button type="button" aria-expanded={open} onClick={() => setOpen((o) => !o)} className="flex w-full items-center gap-1 px-2 py-1 text-left text-2xs text-fg-muted outline-none hover:text-fg focus-visible:ring-2 focus-visible:ring-accent/40">
        <ChevronRight className={cn('size-3 shrink-0 transition-transform', open && 'rotate-90')} aria-hidden />
        <Route className="size-3 shrink-0" aria-hidden />
        <span className="font-medium">Traffic it causes</span>
        <span className="min-w-0 truncate text-fg-subtle">
          {traffic ? '· its flows, exactly' : customized ? '· customized' : '· flows its nodes start while it runs'}
        </span>
      </button>
      {open ? (
        <div className="space-y-1.5 border-t border-border/70 px-2 pb-2 pt-1.5 text-2xs text-fg-muted">
          {!traffic ? (
            <>
              <div className="flex flex-wrap items-center gap-1">
                <span>Flows</span>
                <Select
                  size="sm"
                  className="h-6 w-auto text-xs"
                  value={att.scope ?? 'initiated'}
                  onValueChange={(scope) => set((a) => { a.scope = scope; })}
                  options={[{ value: 'initiated', label: 'started by' }, { value: 'any', label: 'to or from' }]}
                  aria-label="Scope"
                />
                <MultiSelect size="sm" className="min-w-0 flex-1" value={att.origins ?? []} onValueChange={(origins) => set((a) => { a.origins = origins.length ? origins : null; })} options={pick} placeholder="the nodes it runs on" aria-label="Origins" />
              </div>
              <div className="flex flex-wrap items-center gap-1">
                <span>to</span>
                <MultiSelect size="sm" className="min-w-0 flex-1" value={att.targets ?? []} onValueChange={(targets) => set((a) => { a.targets = targets; })} options={pick} placeholder="anywhere" aria-label="Targets" />
                <span>ports</span>
                <div className="w-28">
                  <CommitInput className="h-6 font-mono text-xs" value={att.ports ?? ''} onCommit={(ports) => set((a) => { a.ports = ports; })} placeholder="any (tcp/2404, 502)" aria-label="Ports" spellCheck={false} />
                </div>
              </div>
            </>
          ) : null}
          <div className="space-y-1">
            <p>
              Also caused by it {traffic ? '' : '(e.g. what it runs on another node over ssh)'}:
            </p>
            {(att.flows ?? []).map((f, i) => (
              <div key={f.id} className="group/df flex flex-wrap items-center gap-1">
                <Select size="sm" className="h-6 w-auto min-w-24 text-xs" value={f.from || undefined} onValueChange={(v) => set((a) => { a.flows![i].from = v; })} options={nodeOptions} placeholder="from" aria-label="Declared flow from" />
                <ArrowRight className="size-3 shrink-0 text-fg-subtle" aria-hidden />
                <Select size="sm" className="h-6 w-auto min-w-24 text-xs" value={f.to || undefined} onValueChange={(v) => set((a) => { a.flows![i].to = v; })} options={nodeOptions} placeholder="to" aria-label="Declared flow to" />
                <Select size="sm" className="h-6 w-20 text-xs" value={f.protocol} onValueChange={(protocol) => set((a) => { a.flows![i].protocol = protocol; })} options={FLOW_PROTOCOLS} aria-label="Declared flow protocol" />
                <input
                  type="number"
                  min={0}
                  max={65535}
                  className="h-6 w-16 rounded-md border border-border bg-surface px-1 text-right text-xs tabular-nums text-fg outline-none focus:border-accent"
                  value={f.port ?? ''}
                  placeholder="port"
                  onChange={(e) => set((a) => { a.flows![i].port = e.target.value ? Number(e.target.value) : null; })}
                  aria-label="Declared flow port"
                />
                <IconButton label="Remove declared flow" size="icon-xs" className="opacity-50 group-hover/df:opacity-100" onClick={() => set((a) => { a.flows!.splice(i, 1); })}><Trash2 /></IconButton>
              </div>
            ))}
            <Button size="xs" variant="ghost" onClick={() => set((a) => { (a.flows ??= []).push({ id: generateId('df'), from: '', to: '', protocol: 'tcp', port: null }); })}><Plus /> Declared flow</Button>
          </div>
        </div>
      ) : null}
    </div>
  );
}

/** "+ Command / Loop / Steps / Traffic / Wait" between blocks (on hover) and at the end. */
export function BlockInserter({ onAdd, always }: { onAdd: (kind: DatasetBlockKind) => void; always?: boolean }) {
  const kinds = Object.keys(KINDS) as DatasetBlockKind[];
  return (
    <div className={cn('flex items-center gap-1.5', always ? 'pt-1' : 'h-5 opacity-0 transition-opacity hover:opacity-100 focus-within:opacity-100 has-[[data-state=open]]:opacity-100')}>
      <div className="h-px flex-1 bg-border" />
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          {always ? (
            <Button size="xs" variant="outline"><Plus /> Add block</Button>
          ) : (
            <IconButton label="Insert a block here" size="icon-xs" className="size-5 rounded-full border border-border bg-surface"><Plus /></IconButton>
          )}
        </DropdownMenuTrigger>
        <DropdownMenuContent align="center" className="w-64">
          {kinds.map((k) => (
            <DropdownMenuItem key={k} onSelect={() => onAdd(k)} className="items-start">
              <span className="mt-0.5 text-fg-muted [&_svg]:size-3.5">{KIND_ICONS[k]}</span>
              <span className="min-w-0">
                <span className="block text-xs font-medium text-fg">{KINDS[k].label}</span>
                <span className="block text-2xs text-fg-muted">{KINDS[k].hint}</span>
              </span>
            </DropdownMenuItem>
          ))}
        </DropdownMenuContent>
      </DropdownMenu>
      <div className="h-px flex-1 bg-border" />
    </div>
  );
}
