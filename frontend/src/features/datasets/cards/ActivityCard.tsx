import { useMemo, useState } from 'react';
import { ArrowRight, Boxes, ChevronDown, ChevronUp, Copy, Ellipsis, Hourglass, ListOrdered, Plus, Repeat, SquareTerminal, Trash2, Waves } from 'lucide-react';
import type { Scenario } from '@/types/topology';
import { generateId } from '@/lib/ids';
import { cn } from '@/lib/cn';
import { CommitInput } from '@/shell/inspector/CommitInput';
import { CommitTextarea } from '@/features/tutorials/CommitTextarea';
import {
  Button, DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuLabel, DropdownMenuSeparator, DropdownMenuTrigger,
  IconButton, MultiSelect, Select, type SelectOption,
} from '@/ui';
import {
  backgroundProblem, ensureLabel, estimate, labelOrder, formatDuration, labelColor, newBackground, newStep, sshNodes, stepProblem, stepsFromPhase,
  type BackgroundItem, type Recipe, type RecipeContext, type Step,
} from '../model';
import { LabelPicker } from '../LabelPicker';
import { Card, LabelChip, Segmented } from '../parts';
import { NumberBox } from './NumberBox';

const BG_KINDS: { kind: BackgroundItem['kind']; icon: React.ReactNode; title: string; hint: string }[] = [
  { kind: 'repeat', icon: <Repeat />, title: 'Periodic command', hint: 'Runs at a fixed interval' },
  { kind: 'run', icon: <SquareTerminal />, title: 'Long-running command', hint: 'Runs for the whole recording' },
  { kind: 'traffic', icon: <Waves />, title: 'iperf3 traffic', hint: 'Generated flows between devices' },
];

/** What happens while recording: what runs the whole time, and the steps in order. */
export function ActivityCard({ recipe, ctx, nodeOptions, scenarios, edit, problem }: {
  recipe: Recipe;
  ctx: RecipeContext;
  nodeOptions: SelectOption[];
  scenarios: Scenario[];
  edit: (change: (r: Recipe) => void) => void;
  problem?: boolean;
}) {
  const [openId, setOpenId] = useState<string | null>(null);
  const order = useMemo(() => labelOrder(recipe), [recipe]);
  const lastNode = [...recipe.steps].reverse().find((s) => s.node)?.node ?? recipe.background.find((b) => b.node)?.node;
  const toggle = (id: string) => setOpenId((cur) => (cur === id ? null : id));
  const label = (value: string, assign: (r: Recipe, v: string) => void) => (
    <LabelPicker value={value} order={order} defaultLabel={recipe.default_label} onChange={(v) => edit((r) => { assign(r, v); ensureLabel(r, v); })} />
  );
  const phases = scenarios.flatMap((sc) => sc.phases.map((ph) => ({ id: ph.id, title: `${sc.name} › ${ph.name}`, phase: ph })));

  const addBackground = (kind: BackgroundItem['kind']) => {
    const item = newBackground(kind, kind === 'traffic' ? undefined : lastNode);
    if (kind === 'traffic') item.flows = [{ id: generateId('f').replace(/[^A-Za-z0-9_-]/g, ''), client: '', server: '', protocol: 'tcp', bitrate: '1M', generator: 'iperf3', parallel: 1, direction: 'forward', omit_s: 0 }];
    edit((r) => { r.background.push(item); });
    setOpenId(item.id);
  };
  const addStep = (kind: Step['kind']) => {
    const step = newStep(kind, lastNode);
    edit((r) => { r.steps.push(step); });
    setOpenId(step.id);
  };

  return (
    <Card title="Activity" problem={problem}>
      <div className="space-y-1.5">
        <div className="flex items-center gap-2">
          <span className="text-2xs font-medium uppercase tracking-wide text-fg-muted">Background</span>
          <span className="h-px flex-1 bg-border" />
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <Button size="xs" variant="ghost"><Plus /> Add</Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end" className="w-64">
              {BG_KINDS.map((k) => (
                <DropdownMenuItem key={k.kind} onSelect={() => addBackground(k.kind)} className="items-start">
                  <span className="mt-0.5 text-fg-muted [&_svg]:size-3.5">{k.icon}</span>
                  <span className="min-w-0">
                    <span className="block text-xs font-medium text-fg">{k.title}</span>
                    <span className="block text-2xs text-fg-muted">{k.hint}</span>
                  </span>
                </DropdownMenuItem>
              ))}
            </DropdownMenuContent>
          </DropdownMenu>
        </div>
        {recipe.background.length === 0 ? (
          <p className="text-2xs text-fg-subtle">None</p>
        ) : (
          <ul className="space-y-1">
            {recipe.background.map((b, i) => (
              <Row
                key={b.id}
                open={openId === b.id}
                onToggle={() => toggle(b.id)}
                icon={BG_KINDS.find((k) => k.kind === b.kind)?.icon}
                summary={summarizeBackground(b, ctx, recipe)}
                label={<LabelChip label={b.label} order={order} defaultLabel={recipe.default_label} />}
                problem={backgroundProblem(b, ctx, recipe.groups)}
                onRemove={() => edit((r) => { r.background.splice(i, 1); })}
                onDuplicate={() => edit((r) => { r.background.splice(i + 1, 0, { ...structuredClone(b), id: generateId('bg') }); })}
              >
                {b.kind === 'traffic' ? (
                  <>
                    {recipe.groups.length ? (
                      <Segmented
                        label="Traffic between"
                        value={b.group ? 'groups' : 'flows'}
                        onChange={(v) => edit((r) => { const x = r.background[i]; if (v === 'groups') { x.group = r.groups[0]?.id ?? ''; x.to_group = r.groups[1]?.id ?? r.groups[0]?.id ?? ''; } else { x.group = ''; x.to_group = ''; } })}
                        options={[{ value: 'flows', label: 'Device flows' }, { value: 'groups', label: 'Between groups' }]}
                      />
                    ) : null}
                    {b.group ? (
                      <div className="flex flex-wrap items-center gap-1.5 text-2xs text-fg-muted">
                        <GroupSelect value={b.group} groups={recipe.groups} onChange={(v) => edit((r) => { r.background[i].group = v; })} label="From group" />
                        <ArrowRight className="size-3 shrink-0 text-fg-subtle" aria-hidden />
                        <GroupSelect value={b.to_group} groups={recipe.groups} onChange={(v) => edit((r) => { r.background[i].to_group = v; })} label="To group" />
                        <Select size="sm" className="h-6 w-16 text-xs" value={b.protocol} onValueChange={(protocol) => edit((r) => { r.background[i].protocol = protocol; })} options={[{ value: 'tcp', label: 'TCP' }, { value: 'udp', label: 'UDP' }]} aria-label="Protocol" />
                        <div className="w-16">
                          <CommitInput className="h-6 font-mono text-xs" value={b.bitrate} onCommit={(bitrate) => edit((r) => { r.background[i].bitrate = bitrate || '1M'; })} placeholder="1M" aria-label="Rate per flow" />
                        </div>
                      </div>
                    ) : (
                      <TrafficFlows item={b} ctx={ctx} nodeOptions={nodeOptions} edit={(change) => edit((r) => { change(r.background[i]); })} />
                    )}
                  </>
                ) : (
                  <>
                    <div className="flex flex-wrap items-center gap-1.5 text-2xs text-fg-muted">
                      <span>On</span>
                      <TargetSelect
                        item={b}
                        groups={recipe.groups}
                        ctx={ctx}
                        nodeOptions={nodeOptions}
                        onChange={(v) => edit((r) => { const x = r.background[i]; if (v.startsWith('group:')) { x.group = v.slice(6); x.node = ''; } else { x.node = v; x.group = ''; x.to_group = ''; } })}
                      />
                      {b.kind === 'repeat' ? (
                        <>
                          <span>Interval</span>
                          <NumberBox value={b.every_s} min={0.1} step={0.5} onChange={(v) => edit((r) => { r.background[i].every_s = Math.max(v, 0.1); })} label="Interval (seconds)" />
                          <span>s</span>
                        </>
                      ) : null}
                    </div>
                    <CommitTextarea
                      className="px-1.5 py-1 font-mono text-xs"
                      value={b.command}
                      onCommit={(command) => edit((r) => { r.background[i].command = command; })}
                      placeholder={b.group ? 'e.g. curl -s http://{to}/ >/dev/null' : b.kind === 'repeat' ? 'e.g. c104-poll 10.0.3.50' : 'e.g. python3 -m http.server 80'}
                      aria-label="Command"
                      spellCheck={false}
                    />
                    {b.group ? (
                      <div className="flex flex-wrap items-center gap-1.5 text-2xs text-fg-muted">
                        <span>{'{to}'}</span>
                        <GroupSelect value={b.to_group} groups={recipe.groups} onChange={(v) => edit((r) => { r.background[i].to_group = v; })} label="Destination group" none="No destination" />
                        <span className="text-fg-subtle">each device cycles through its addresses</span>
                      </div>
                    ) : null}
                  </>
                )}
                <div className="flex items-center gap-1.5 text-2xs text-fg-muted">
                  <span>Label</span>
                  {label(b.label, (r, v) => { r.background[i].label = v; })}
                </div>
              </Row>
            ))}
          </ul>
        )}
      </div>

      <div className="space-y-1.5 pt-1">
        <div className="flex items-center gap-2">
          <span className="text-2xs font-medium uppercase tracking-wide text-fg-muted">Steps</span>
          <span className="h-px flex-1 bg-border" />
          <Button size="xs" variant="ghost" onClick={() => addStep('command')}><Plus /> Step</Button>
          <Button size="xs" variant="ghost" onClick={() => addStep('wait')}><Hourglass /> Wait</Button>
          {phases.length ? (
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <IconButton label="Import from scenario" size="icon-xs"><ListOrdered /></IconButton>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end">
                <DropdownMenuLabel>Import scenario phase</DropdownMenuLabel>
                {phases.map((p) => (
                  <DropdownMenuItem key={p.id} onSelect={() => edit((r) => { r.steps.push(...stepsFromPhase(p.phase)); })}>{p.title}</DropdownMenuItem>
                ))}
              </DropdownMenuContent>
            </DropdownMenu>
          ) : null}
        </div>
        {recipe.steps.length === 0 ? (
          <p className="text-2xs text-fg-subtle">None. Steps run in sequence.</p>
        ) : (
          <>
            <DurationStrip recipe={recipe} order={order} />
            <ol className="space-y-1">
              {recipe.steps.map((s, i) => (
                <Row
                  key={s.id}
                  index={i + 1}
                  open={openId === s.id}
                  onToggle={() => toggle(s.id)}
                  icon={s.kind === 'wait' ? <Hourglass /> : undefined}
                  summary={summarizeStep(s, ctx)}
                  label={s.kind === 'wait' ? null : <LabelChip label={s.label} order={order} defaultLabel={recipe.default_label} />}
                  problem={stepProblem(s, ctx)}
                  onRemove={() => edit((r) => { r.steps.splice(i, 1); })}
                  onDuplicate={() => edit((r) => { r.steps.splice(i + 1, 0, { ...structuredClone(s), id: generateId('step') }); })}
                  onMove={(d) => edit((r) => { const [m] = r.steps.splice(i, 1); r.steps.splice(i + d, 0, m); })}
                  canUp={i > 0}
                  canDown={i < recipe.steps.length - 1}
                >
                  {s.kind === 'wait' ? (
                    <div className="flex items-center gap-1.5 text-2xs text-fg-muted">
                      <span>Wait</span>
                      <NumberBox value={s.seconds ?? 30} min={1} step={5} onChange={(v) => edit((r) => { r.steps[i].seconds = Math.max(v, 1); })} label="Wait seconds" width="w-16" />
                      <span>s</span>
                    </div>
                  ) : (
                    <StepFields step={s} ctx={ctx} nodeOptions={nodeOptions} labelPicker={label(s.label, (r, v) => { r.steps[i].label = v; })} edit={(change) => edit((r) => { change(r.steps[i]); })} />
                  )}
                </Row>
              ))}
            </ol>
          </>
        )}
      </div>
    </Card>
  );
}

function summarizeBackground(b: BackgroundItem, ctx: RecipeContext, recipe: Recipe): React.ReactNode {
  const name = (id: string) => ctx.nodes.get(id)?.name ?? (id || '?');
  const group = (id: string) => recipe.groups.find((g) => g.id === id)?.name ?? (id ? 'removed group' : '?');
  if (b.group) {
    return (
      <>
        <Boxes className="size-3 shrink-0 text-fg-subtle" aria-hidden />
        <span className="shrink-0 font-medium">{group(b.group)}</span>
        {b.kind === 'traffic' ? (
          <span className="truncate text-fg-muted">→ {group(b.to_group)} · {b.bitrate}</span>
        ) : (
          <span className="truncate font-mono text-fg-muted">$ {b.command || '…'}</span>
        )}
        {b.kind === 'repeat' ? <span className="shrink-0 text-fg-subtle">every {b.every_s}s</span> : null}
      </>
    );
  }
  if (b.kind === 'traffic') {
    return <span className="truncate">{b.flows.map((f) => `${name(f.client)} → ${name(f.server)}`).join(', ') || 'No flows'}</span>;
  }
  if (!b.node && !b.command) return <span className="truncate text-fg-subtle">Not configured</span>;
  return (
    <>
      <span className="shrink-0 font-medium">{name(b.node)}</span>
      <span className="truncate font-mono text-fg-muted">$ {b.command || '…'}</span>
      {b.kind === 'repeat' ? <span className="shrink-0 text-fg-subtle">every {b.every_s}s</span> : null}
    </>
  );
}

function summarizeStep(s: Step, ctx: RecipeContext): React.ReactNode {
  if (s.kind === 'wait') return <span className="text-fg-muted">Wait {formatDuration(s.seconds ?? 0)}</span>;
  if (!s.node && !s.command) return <span className="truncate text-fg-subtle">Not configured</span>;
  return (
    <>
      <span className="shrink-0 font-medium">{ctx.nodes.get(s.node)?.name ?? (s.node || '?')}</span>
      <span className="truncate font-mono text-fg-muted">$ {s.command || '…'}</span>
    </>
  );
}

/** One activity: a single line until opened, then its fields. */
function Row({ index, open, onToggle, icon, summary, label, problem, onRemove, onDuplicate, onMove, canUp, canDown, children }: {
  index?: number;
  open: boolean;
  onToggle: () => void;
  icon?: React.ReactNode;
  summary: React.ReactNode;
  label: React.ReactNode;
  problem: string | null;
  onRemove: () => void;
  onDuplicate: () => void;
  onMove?: (delta: number) => void;
  canUp?: boolean;
  canDown?: boolean;
  children: React.ReactNode;
}) {
  return (
    <li className={cn('group/row rounded-md border bg-surface', open ? 'border-border-strong' : problem ? 'border-warning/50' : 'border-border')}>
      <div className="flex min-w-0 items-center gap-1.5 py-1 pl-2 pr-1 text-xs">
        <button type="button" onClick={onToggle} aria-expanded={open} className="flex min-w-0 flex-1 items-center gap-1.5 text-left outline-none focus-visible:ring-2 focus-visible:ring-accent/40">
          {index != null ? <span className="w-4 shrink-0 text-right text-2xs tabular-nums text-fg-subtle">{index}</span> : null}
          {icon ? <span className="shrink-0 text-fg-subtle [&_svg]:size-3.5">{icon}</span> : null}
          <span className="flex min-w-0 flex-1 items-center gap-1.5">{summary}</span>
          {label ? <span className="max-w-[40%] shrink-0">{label}</span> : null}
        </button>
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <IconButton label="Actions" size="icon-xs" className="opacity-60 group-hover/row:opacity-100"><Ellipsis /></IconButton>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end">
            {onMove ? (
              <>
                <DropdownMenuItem disabled={!canUp} onSelect={() => onMove(-1)}><ChevronUp /> Move up</DropdownMenuItem>
                <DropdownMenuItem disabled={!canDown} onSelect={() => onMove(1)}><ChevronDown /> Move down</DropdownMenuItem>
              </>
            ) : null}
            <DropdownMenuItem onSelect={onDuplicate}><Copy /> Duplicate</DropdownMenuItem>
            <DropdownMenuSeparator />
            <DropdownMenuItem variant="danger" onSelect={onRemove}><Trash2 /> Remove</DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      </div>
      {open ? <div className="space-y-1.5 border-t border-border/70 px-2 pb-2 pt-1.5">{children}</div> : null}
      {problem && !open ? <p className="px-2 pb-1 text-2xs text-warning">{problem}</p> : null}
      {problem && open ? <p className="px-2 pb-2 text-2xs text-warning">{problem}</p> : null}
    </li>
  );
}

function NodeSelect({ value, ctx, nodeOptions, onChange, label = 'Device' }: { value: string; ctx: RecipeContext; nodeOptions: SelectOption[]; onChange: (v: string) => void; label?: string }) {
  return (
    <Select
      size="sm"
      className="h-6 w-auto min-w-28 max-w-[60%] text-xs"
      value={value && ctx.nodes.has(value) ? value : undefined}
      onValueChange={onChange}
      options={nodeOptions}
      placeholder={value ? 'Device removed' : 'Select device'}
      aria-label={label}
    />
  );
}

function GroupSelect({ value, groups, onChange, label, none }: { value: string; groups: Recipe['groups']; onChange: (v: string) => void; label: string; none?: string }) {
  const options: SelectOption[] = [...(none ? [{ value: '-', label: none }] : []), ...groups.map((g) => ({ value: g.id, label: g.name }))];
  return (
    <Select
      size="sm"
      className="h-6 w-auto min-w-24 max-w-[45%] text-xs"
      value={value && groups.some((g) => g.id === value) ? value : none ? '-' : undefined}
      onValueChange={(v) => onChange(v === '-' ? '' : v)}
      options={options}
      placeholder={value ? 'Group removed' : 'Select group'}
      aria-label={label}
    />
  );
}

/** Where a command runs: a device, or every device of a group. */
function TargetSelect({ item, groups, ctx, nodeOptions, onChange }: { item: BackgroundItem; groups: Recipe['groups']; ctx: RecipeContext; nodeOptions: SelectOption[]; onChange: (v: string) => void }) {
  const options: SelectOption[] = [
    ...groups.map((g) => ({ value: `group:${g.id}`, label: `Each of ${g.name}`, group: 'Groups' })),
    ...nodeOptions.map((o) => ({ ...o, group: groups.length ? 'Devices' : undefined })),
  ];
  const value = item.group ? `group:${item.group}` : item.node && ctx.nodes.has(item.node) ? item.node : undefined;
  return (
    <Select
      size="sm"
      className="h-6 w-auto min-w-28 max-w-[60%] text-xs"
      value={value}
      onValueChange={onChange}
      options={options}
      placeholder={item.node || item.group ? 'Removed' : 'Select device or group'}
      aria-label="Runs on"
    />
  );
}

function StepFields({ step, ctx, nodeOptions, labelPicker, edit }: {
  step: Step;
  ctx: RecipeContext;
  nodeOptions: SelectOption[];
  labelPicker: React.ReactNode;
  edit: (change: (s: Step) => void) => void;
}) {
  const via = sshNodes(step.command, ctx.nodes).filter((n) => n.id !== step.node);
  const [more, setMore] = useState(!!step.seconds || !!step.also_from?.length);
  const pick = nodeOptions.map((o) => ({ value: o.value, label: String(o.label) }));
  return (
    <>
      <div className="flex items-center gap-1.5 text-2xs text-fg-muted">
        <span>Device</span>
        <NodeSelect value={step.node} ctx={ctx} nodeOptions={nodeOptions} onChange={(v) => edit((s) => { s.node = v; })} />
      </div>
      <CommitTextarea className="px-1.5 py-1 font-mono text-xs" value={step.command} onCommit={(command) => edit((s) => { s.command = command; })} placeholder="e.g. nmap -sn 10.0.5.0/24" aria-label="Command" spellCheck={false} />
      <div className="flex flex-wrap items-center gap-1.5 text-2xs text-fg-muted">
        <span>Label</span>
        {labelPicker}
        {via.length ? <span className="text-fg-subtle">+ {via.map((n) => n.name).join(', ')} (via ssh)</span> : null}
      </div>
      {more ? (
        <div className="space-y-1.5 rounded-md bg-surface-2/50 p-1.5 text-2xs text-fg-muted">
          <div className="flex items-center gap-1.5">
            <span>Timeout</span>
            <input
              type="number"
              min={1}
              className="h-6 w-16 rounded-md border border-border bg-surface px-1 text-right text-xs tabular-nums text-fg outline-none focus:border-accent"
              value={step.seconds ?? ''}
              placeholder="none"
              onChange={(e) => edit((s) => { s.seconds = e.target.value && Number(e.target.value) > 0 ? Number(e.target.value) : null; })}
              aria-label="Timeout (seconds)"
            />
            <span>s</span>
          </div>
          <div className="flex items-center gap-1.5">
            <span className="shrink-0">Also label</span>
            <MultiSelect size="sm" className="min-w-0 flex-1" value={step.also_from ?? []} onValueChange={(v) => edit((s) => { s.also_from = v; })} options={pick} placeholder="Devices" aria-label="Also label traffic from" />
          </div>
        </div>
      ) : (
        <button type="button" className="text-2xs text-accent hover:underline" onClick={() => setMore(true)}>Advanced</button>
      )}
    </>
  );
}

function TrafficFlows({ item, ctx, nodeOptions, edit }: {
  item: BackgroundItem;
  ctx: RecipeContext;
  nodeOptions: SelectOption[];
  edit: (change: (b: BackgroundItem) => void) => void;
}) {
  return (
    <div className="space-y-1">
      {item.flows.map((f, j) => (
        <div key={f.id} className="group/flow flex flex-wrap items-center gap-1">
          <NodeSelect value={f.client} ctx={ctx} nodeOptions={nodeOptions} onChange={(v) => edit((b) => { b.flows[j].client = v; })} label="Sender" />
          <ArrowRight className="size-3 shrink-0 text-fg-subtle" aria-hidden />
          <NodeSelect value={f.server} ctx={ctx} nodeOptions={nodeOptions} onChange={(v) => edit((b) => { b.flows[j].server = v; })} label="Receiver" />
          <Select size="sm" className="h-6 w-16 text-xs" value={f.protocol ?? 'tcp'} onValueChange={(protocol) => edit((b) => { b.flows[j].protocol = protocol; })} options={[{ value: 'tcp', label: 'TCP' }, { value: 'udp', label: 'UDP' }]} aria-label="Protocol" />
          <div className="w-16">
            <CommitInput className="h-6 font-mono text-xs" value={f.bitrate ?? ''} onCommit={(bitrate) => edit((b) => { b.flows[j].bitrate = bitrate || null; })} placeholder="max" aria-label="Rate" />
          </div>
          <IconButton label="Remove flow" size="icon-xs" className="opacity-50 group-hover/flow:opacity-100" onClick={() => edit((b) => { b.flows.splice(j, 1); })}><Trash2 /></IconButton>
        </div>
      ))}
      <Button size="xs" variant="ghost" onClick={() => edit((b) => { b.flows.push({ id: generateId('f').replace(/[^A-Za-z0-9_-]/g, ''), client: '', server: '', protocol: 'tcp', bitrate: '1M', generator: 'iperf3', parallel: 1, direction: 'forward', omit_s: 0 }); })}><Plus /> Flow</Button>
    </div>
  );
}

/** The steps on a time axis, coloured by label ("until done" ones are a guess, hatched). */
function DurationStrip({ recipe, order }: { recipe: Recipe; order: readonly string[] }) {
  const { segments, total } = estimate(recipe);
  const span = Math.max(total, 1);
  return (
    <div className="space-y-0.5">
      <div className="flex h-2 w-full overflow-hidden rounded-full bg-surface-2" role="img" aria-label={`About ${formatDuration(total)} of steps`}>
        {segments.map((s) => (
          <div
            key={s.id}
            title={s.label || 'no label'}
            className={cn('h-full border-r border-surface', s.estimated && 'opacity-60')}
            style={{
              width: `${(100 * Math.max(s.end - s.start, 0.0001)) / span}%`,
              background: s.label ? labelColor(order, s.label, recipe.default_label) : 'var(--border-strong)',
              backgroundImage: s.estimated ? 'repeating-linear-gradient(135deg, transparent 0 3px, color-mix(in srgb, var(--surface) 45%, transparent) 3px 6px)' : undefined,
            }}
          />
        ))}
      </div>
      <div className="flex justify-between text-[10px] tabular-nums text-fg-subtle">
        <span>0s</span>
        <span>≈ {formatDuration(total)}{recipe.options.duration_s ? ' (fixed)' : ''}</span>
      </div>
    </div>
  );
}
