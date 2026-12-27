import { useMemo, useState } from 'react';
import { ChevronDown, ChevronUp, Copy, Ellipsis, Globe, Hourglass, ListOrdered, Plus, SquareTerminal, Trash2, Waves } from 'lucide-react';
import type { Scenario } from '@/types/topology';
import { generateId } from '@/lib/ids';
import { cn } from '@/lib/cn';
import { CommitInput } from '@/shell/inspector/CommitInput';
import { CommitTextarea } from '@/features/tutorials/CommitTextarea';
import {
  Button, DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuSub, DropdownMenuSubContent, DropdownMenuSubTrigger,
  DropdownMenuTrigger, IconButton, Switch,
} from '@/ui';
import {
  activityBlocks, activityFromPhase, activityProblem, activityTimings, ensureLabel, formatDuration, itemTitle, labelOrder, newActivity, planBlocks, usesTarget,
  type Activity, type Options, type Recipe, type RecipeContext, type Targets,
} from '../model';
import { describeTargets, hasTargets, namesOf, type Group } from '../groups';
import { LabelPicker } from '../LabelPicker';
import { Card, Disclosure, EmptyHint, Field, FieldGroup, FieldLabel, LabelChip, Segmented } from '../parts';
import { TargetPicker } from '../TargetPicker';
import { TimelinePreview } from '../TimelinePreview';
import { everydayWhat, PACES, paceHint } from '@/features/traffic/everyday';
import { NumberBox } from './NumberBox';

const SUBTITLE = 'What the lab does while recording, in order. The traffic an item starts gets its label.';

const TIPS = {
  card: 'What happens while recording, in order. Each item starts after the previous one ends, or together with it. Click a bar of the timeline to open its item.',
  runOn: 'The devices the command runs on: devices, every member of a capture group, or every host of a subnet.',
  command: 'Runs in each device’s shell. {target} is replaced by a target’s address.',
  targets: 'The addresses {target} takes. Run once, the command runs once per target, in order; repeating, each device cycles through them in its own order.',
  repeat: 'Runs the command again this many seconds after it exits. A command that never exits (such as ping) is never repeated.',
  start: 'After previous: once the previous item ends (items that run until the end never hold the next one back). With previous: at the same time as it.',
  stop: 'When it exits: when the command finishes on every device. After: stopped after a set time. At the end: kept running until the recording ends.',
  label: 'The traffic these devices start while this item runs, plus any host it reaches over ssh, gets this label. With targets, only the traffic toward them.',
  also: 'More devices whose traffic this item causes, e.g. a bot it controls; their traffic while it runs gets its label too.',
  from: 'The devices that send.',
  to: 'The devices that receive; each sender is paired with one of them in turn.',
  rate: 'Per flow, e.g. 500K, 1M, 10M.',
  toEveryday: 'The devices whose own services are asked; every sender asks every one of them. A device that doesn’t answer is named in the recording.',
  service: 'Requests at random moments, like real users: web pages, DNS lookups, or Modbus reads (it never writes). Only the connections it makes get its label.',
  seed: 'The same seed repeats the same pattern. Change it to record a different one.',
  ends: 'With the activity: once the last item that ends by itself is done (anything still running is stopped then). After a set time: whatever is running then.',
};

const KINDS: { kind: Activity['kind']; icon: React.ReactNode; title: string }[] = [
  { kind: 'command', icon: <SquareTerminal />, title: 'Command' },
  { kind: 'traffic', icon: <Waves />, title: 'Traffic (iperf3)' },
  { kind: 'everyday', icon: <Globe />, title: 'Everyday traffic' },
  { kind: 'wait', icon: <Hourglass />, title: 'Wait' },
];

/** What happens while recording: one timeline of commands, traffic and waits. */
export function ActivityCard({ recipe, ctx, scenarios, edit, problem }: {
  recipe: Recipe;
  ctx: RecipeContext;
  scenarios: Scenario[];
  edit: (change: (r: Recipe) => void) => void;
  problem?: boolean;
}) {
  const [openId, setOpenId] = useState<string | null>(null);
  const order = useMemo(() => labelOrder(recipe), [recipe]);
  const names = useMemo(() => namesOf(ctx.topology, recipe.groups), [ctx.topology, recipe.groups]);
  const describe = (t: Targets) => describeTargets(t, names);
  const lastNode = [...recipe.activity].reverse().find((a) => a.on.nodes.length === 1)?.on.nodes[0];
  const phases = scenarios.flatMap((sc) => sc.phases.map((ph) => ({ id: ph.id, title: `${sc.name} › ${ph.name}`, phase: ph })));
  const label = (value: string, assign: (a: Activity, v: string) => void, i: number) => (
    <LabelPicker value={value} order={order} defaultLabel={recipe.default_label} onChange={(v) => edit((r) => { assign(r.activity[i], v); ensureLabel(r, v); })} />
  );
  const timeline = useMemo(
    () => planBlocks(activityBlocks(recipe, (a, i) => `${i + 1}. ${itemTitle(a, describe)}`), recipe.options.duration_s),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [recipe.activity, recipe.options.duration_s, names],
  );
  const timings = useMemo(() => activityTimings(recipe.activity), [recipe.activity]);

  const add = (kind: Activity['kind']) => {
    const item = newActivity(kind, kind === 'command' ? lastNode : undefined);
    edit((r) => { r.activity.push(item); });
    setOpenId(item.id);
  };
  const fromPhase = (phase: Scenario['phases'][number]) => edit((r) => { r.activity.push(...activityFromPhase(phase)); });
  // A bar of the timeline opens its item, scrolled into view.
  const select = (id: string) => {
    setOpenId(id);
    requestAnimationFrame(() => document.getElementById(`activity-${id}`)?.scrollIntoView({ block: 'nearest', behavior: 'smooth' }));
  };

  return (
    <Card
      title="Activity"
      step={2}
      subtitle={SUBTITLE}
      tip={TIPS.card}
      hint={recipe.activity.length ? `≈ ${formatDuration(timeline.total)}${recipe.options.duration_s ? ' (set)' : ''}` : undefined}
      problem={problem}
      action={
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <Button size="xs" variant="ghost"><Plus /> Add</Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end" className="w-52">
            {KINDS.map((k) => (
              <DropdownMenuItem key={k.kind} onSelect={() => add(k.kind)}>{k.icon} {k.title}</DropdownMenuItem>
            ))}
            {phases.length ? (
              <>
                <DropdownMenuSeparator />
                <DropdownMenuSub>
                  <DropdownMenuSubTrigger><ListOrdered /> From a scenario phase</DropdownMenuSubTrigger>
                  <DropdownMenuSubContent>
                    {phases.map((p) => (
                      <DropdownMenuItem key={p.id} onSelect={() => fromPhase(p.phase)}>{p.title}</DropdownMenuItem>
                    ))}
                  </DropdownMenuSubContent>
                </DropdownMenuSub>
              </>
            ) : null}
          </DropdownMenuContent>
        </DropdownMenu>
      }
    >
      {recipe.activity.length ? (
        <>
          <TimelinePreview bars={timeline.bars} total={timeline.total} order={order} defaultLabel={recipe.default_label} compact onSelect={select} />
          <ol className="space-y-1">
            {recipe.activity.map((a, i) => (
              <Row
                key={a.id}
                id={`activity-${a.id}`}
                index={i + 1}
                open={openId === a.id}
                onToggle={() => setOpenId((cur) => (cur === a.id ? null : a.id))}
                summary={<Summary item={a} timing={timings[i]} describe={describe} />}
                label={a.kind === 'wait' ? null : <LabelChip label={a.label} order={order} defaultLabel={recipe.default_label} />}
                problem={activityProblem(a, ctx, recipe.groups)}
                onRemove={() => edit((r) => { r.activity.splice(i, 1); })}
                onDuplicate={() => edit((r) => { r.activity.splice(i + 1, 0, { ...structuredClone(a), id: generateId('act') }); })}
                onMove={(d) => edit((r) => { const [m] = r.activity.splice(i, 1); r.activity.splice(i + d, 0, m); })}
                canUp={i > 0}
                canDown={i < recipe.activity.length - 1}
              >
                <ItemEditor
                  item={a}
                  first={i === 0}
                  groups={recipe.groups}
                  ctx={ctx}
                  labelPicker={label(a.label, (x, v) => { x.label = v; }, i)}
                  edit={(change) => edit((r) => { change(r.activity[i]); })}
                />
              </Row>
            ))}
          </ol>
        </>
      ) : (
        <EmptyHint text="Add what should happen while recording: commands on devices, traffic between them, or a pause.">
          <Button size="xs" variant="secondary" onClick={() => add('command')}><SquareTerminal /> Command</Button>
          <Button size="xs" variant="secondary" onClick={() => add('traffic')}><Waves /> Traffic</Button>
          <Button size="xs" variant="secondary" onClick={() => add('everyday')}><Globe /> Everyday traffic</Button>
          <Button size="xs" variant="secondary" onClick={() => add('wait')}><Hourglass /> Wait</Button>
          {phases.length ? (
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <Button size="xs" variant="ghost"><ListOrdered /> From a scenario phase</Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="start">
                {phases.map((p) => <DropdownMenuItem key={p.id} onSelect={() => fromPhase(p.phase)}>{p.title}</DropdownMenuItem>)}
              </DropdownMenuContent>
            </DropdownMenu>
          ) : null}
        </EmptyHint>
      )}
      <EndsField options={recipe.options} edit={(change) => edit((r) => { change(r.options); })} />
    </Card>
  );
}

/** An item in two lines: who runs what (and its label, beside), then when, in words. */
function Summary({ item: a, timing, describe }: { item: Activity; timing: string; describe: (t: Targets) => string }) {
  let head: React.ReactNode;
  if (a.kind === 'wait') {
    head = <><Hourglass className="size-3 shrink-0 text-fg-subtle" aria-hidden /><span className="text-fg">Wait {formatDuration(a.seconds ?? 0)}</span></>;
  } else if (a.kind === 'traffic' || a.kind === 'everyday') {
    const Icon = a.kind === 'traffic' ? Waves : Globe;
    head = (
      <>
        <Icon className="size-3 shrink-0 text-fg-subtle" aria-hidden />
        <span className="min-w-0 truncate"><span className="font-medium">{describe(a.on)}</span> <span className="text-fg-subtle">→</span> {describe(a.to)}</span>
        <span className="shrink-0 text-fg-subtle">{a.kind === 'traffic' ? `${a.protocol.toUpperCase()} ${a.bitrate}` : everydayWhat(a.service, a.pace)}</span>
      </>
    );
  } else if (!hasTargets(a.on) && !a.command) {
    head = <span className="truncate text-fg-subtle">Not set up yet: pick devices and a command</span>;
  } else {
    head = (
      <>
        <span className="shrink-0 font-medium">{describe(a.on)}</span>
        <span className="min-w-0 truncate font-mono text-fg-muted">$ {a.command || '…'}</span>
      </>
    );
  }
  const targets = a.kind === 'command' && hasTargets(a.to) ? ` · {target} = ${describe(a.to)}` : '';
  return (
    <span className="flex min-w-0 flex-1 flex-col gap-0.5">
      <span className="flex min-w-0 items-center gap-1.5">{head}</span>
      <span className="text-2xs leading-snug text-fg-subtle">{timing}{targets}</span>
    </span>
  );
}

/** One item: a single line until opened, then its fields. */
function Row({ id, index, open, onToggle, summary, label, problem, onRemove, onDuplicate, onMove, canUp, canDown, children }: {
  id: string;
  index: number;
  open: boolean;
  onToggle: () => void;
  summary: React.ReactNode;
  label: React.ReactNode;
  problem: string | null;
  onRemove: () => void;
  onDuplicate: () => void;
  onMove: (delta: number) => void;
  canUp: boolean;
  canDown: boolean;
  children: React.ReactNode;
}) {
  return (
    <li id={id} className={cn('group/row scroll-mt-2 rounded-md border bg-surface', open ? 'border-border-strong' : problem ? 'border-warning/50' : 'border-border')}>
      <div className="flex min-w-0 items-start gap-1.5 py-1 pl-1.5 pr-1 text-xs">
        <button type="button" onClick={onToggle} aria-expanded={open} className="flex min-w-0 flex-1 items-start gap-1.5 text-left outline-none focus-visible:ring-2 focus-visible:ring-accent/40">
          <span className="w-4 shrink-0 pt-px text-right text-2xs tabular-nums text-fg-subtle">{index}</span>
          {summary}
          {label ? <span className="max-w-[35%] shrink-0 pt-px">{label}</span> : null}
        </button>
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <IconButton label="Actions" size="icon-xs" className="opacity-60 group-hover/row:opacity-100"><Ellipsis /></IconButton>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end">
            <DropdownMenuItem disabled={!canUp} onSelect={() => onMove(-1)}><ChevronUp /> Move up</DropdownMenuItem>
            <DropdownMenuItem disabled={!canDown} onSelect={() => onMove(1)}><ChevronDown /> Move down</DropdownMenuItem>
            <DropdownMenuItem onSelect={onDuplicate}><Copy /> Duplicate</DropdownMenuItem>
            <DropdownMenuSeparator />
            <DropdownMenuItem variant="danger" onSelect={onRemove}><Trash2 /> Remove</DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      </div>
      {open ? <div className="space-y-2 border-t border-border/70 px-2 pb-2 pt-2">{children}</div> : null}
      {problem ? <p className={cn('px-2 text-2xs text-warning', open ? 'pb-2' : 'pb-1')}>{problem}</p> : null}
    </li>
  );
}

function ItemEditor({ item: a, first, groups, ctx, labelPicker, edit }: {
  item: Activity;
  first: boolean;
  groups: readonly Group[];
  ctx: RecipeContext;
  labelPicker: React.ReactNode;
  edit: (change: (a: Activity) => void) => void;
}) {
  if (a.kind === 'wait') {
    return (
      <Field label="Wait">
        <div className="flex items-center gap-1.5 text-2xs text-fg-muted">
          <NumberBox value={a.seconds ?? 30} min={1} step={5} width="w-16" onChange={(v) => edit((x) => { x.seconds = v; })} label="Wait seconds" />
          <span>s</span>
        </div>
      </Field>
    );
  }
  const start = first ? (
    <span className="text-2xs text-fg-muted">At the start</span>
  ) : (
    <Segmented
      label="Start"
      value={a.start}
      onChange={(v) => edit((x) => { x.start = v; })}
      options={[{ value: 'after', label: 'After previous' }, { value: 'with', label: 'With previous' }]}
    />
  );
  const repeating = a.kind === 'command' && !!a.repeat_s;
  const exits = a.kind === 'command' && !repeating;
  const stopValue = !exits && a.stop === 'exit' ? 'end' : a.stop;
  const stop = (
    <div className="flex flex-wrap items-center gap-1.5">
      <Segmented
        label="Stop"
        value={stopValue}
        onChange={(v) => edit((x) => { x.stop = v; if (v === 'after' && !x.seconds) x.seconds = 60; })}
        options={[
          ...(a.kind === 'command' ? [{ value: 'exit' as const, label: 'When it exits', disabled: repeating }] : []),
          { value: 'after', label: 'After' },
          { value: 'end', label: 'At the end' },
        ]}
      />
      {stopValue === 'after' ? (
        <span className="flex items-center gap-1 text-2xs text-fg-muted">
          <NumberBox value={a.seconds ?? 60} min={1} step={10} width="w-16" onChange={(v) => edit((x) => { x.seconds = v; })} label="Stop after seconds" />
          s
        </span>
      ) : null}
    </div>
  );

  if (a.kind === 'traffic' || a.kind === 'everyday') {
    return (
      <>
        <FieldGroup title="What">
          <Field label="From" tip={TIPS.from}>
            <TargetPicker value={a.on} onChange={(t) => edit((x) => { x.on = t; })} groups={groups} ctx={ctx} ariaLabel="From" emptyText="No devices" />
          </Field>
          <Field label="To" tip={a.kind === 'traffic' ? TIPS.to : TIPS.toEveryday}>
            <TargetPicker value={a.to} onChange={(t) => edit((x) => { x.to = t; })} groups={groups} ctx={ctx} ariaLabel="To" emptyText="No devices" />
          </Field>
          {a.kind === 'everyday' ? (
            <>
              <Field label="Type" tip={TIPS.service}>
                <Segmented label="Type" value={a.service} onChange={(v) => edit((x) => { x.service = v; })} options={[{ value: 'web', label: 'Web' }, { value: 'dns', label: 'DNS' }, { value: 'modbus', label: 'Modbus' }]} />
              </Field>
              <Field label="Pace" tip={`${paceHint(a.service, a.pace)}, from each sender to each receiver.`}>
                <Segmented label="Pace" value={a.pace} onChange={(v) => edit((x) => { x.pace = v; })} options={PACES} />
              </Field>
              <Disclosure count={a.seed === 1 ? 0 : 1}>
                <Field label="Seed" tip={TIPS.seed}>
                  <NumberBox value={a.seed} min={0} step={1} width="w-16" onChange={(v) => edit((x) => { x.seed = Math.round(v); })} label="Seed" />
                </Field>
              </Disclosure>
            </>
          ) : (
            <Field label="Protocol">
              <div className="flex items-center gap-2">
                <Segmented label="Protocol" value={a.protocol} onChange={(v) => edit((x) => { x.protocol = v; })} options={[{ value: 'tcp', label: 'TCP' }, { value: 'udp', label: 'UDP' }]} />
                <FieldLabel tip={TIPS.rate}>Rate</FieldLabel>
                <div className="w-16">
                  <CommitInput className="h-6 font-mono text-xs" value={a.bitrate} onCommit={(bitrate) => edit((x) => { x.bitrate = bitrate.trim() || '1M'; })} placeholder="1M" aria-label="Rate per flow" />
                </div>
              </div>
            </Field>
          )}
        </FieldGroup>
        <FieldGroup title="When">
          <Field label="Start" tip={TIPS.start}>{start}</Field>
          <Field label="Stop" tip={TIPS.stop}>{stop}</Field>
        </FieldGroup>
        <FieldGroup title="Labeling">
          <Field label="Label" tip={TIPS.label}>{labelPicker}</Field>
        </FieldGroup>
      </>
    );
  }

  const usesPlaceholder = usesTarget(a.command);
  return (
    <>
      <FieldGroup title="What">
        <Field label="Run on" tip={TIPS.runOn}>
          <TargetPicker value={a.on} onChange={(t) => edit((x) => { x.on = t; })} groups={groups} ctx={ctx} ariaLabel="Run on" emptyText="No devices" />
        </Field>
        <Field label="Command" tip={TIPS.command}>
          <CommitTextarea
            className="px-1.5 py-1 font-mono text-xs"
            value={a.command}
            onCommit={(command) => edit((x) => { x.command = command; })}
            placeholder="e.g. curl -s http://{target}/"
            aria-label="Command"
            spellCheck={false}
          />
        </Field>
        <Field label="Targets" tip={TIPS.targets}>
          <TargetPicker value={a.to} onChange={(t) => edit((x) => { x.to = t; })} groups={groups} ctx={ctx} ariaLabel="Targets" emptyText="None" />
          {!usesPlaceholder ? (
            <p className="flex flex-wrap items-center gap-1 text-2xs text-fg-subtle">
              <span>Put <code className="font-mono text-fg-muted">{'{target}'}</code> in the command to run it against each target.</span>
              <Button size="xs" variant="ghost" className="h-5 px-1" onClick={() => edit((x) => { x.command = x.command.trim() ? `${x.command.trimEnd()} {target}` : '{target}'; })}>
                Insert {'{target}'}
              </Button>
            </p>
          ) : null}
        </Field>
      </FieldGroup>
      <FieldGroup title="When">
        <Field label="Repeat" tip={TIPS.repeat}>
          <div className="flex items-center gap-1.5 text-2xs text-fg-muted">
            <Switch
              checked={repeating}
              onCheckedChange={(on) => edit((x) => { x.repeat_s = on ? x.repeat_s || 30 : null; if (on && x.stop === 'exit') x.stop = 'end'; })}
              aria-label="Repeat"
            />
            {repeating ? (
              <>
                <span>every</span>
                <NumberBox value={a.repeat_s ?? 30} min={0.1} step={5} width="w-14" onChange={(v) => edit((x) => { x.repeat_s = v; })} label="Repeat every seconds" />
                <span>s</span>
              </>
            ) : null}
          </div>
        </Field>
        <Field label="Start" tip={TIPS.start}>{start}</Field>
        <Field label="Stop" tip={TIPS.stop}>{stop}</Field>
      </FieldGroup>
      <FieldGroup title="Labeling">
        <Field label="Label" tip={TIPS.label}>{labelPicker}</Field>
        <Disclosure count={hasTargets(a.also) ? 1 : 0}>
          <Field label="Also label" tip={TIPS.also}>
            <TargetPicker value={a.also} onChange={(t) => edit((x) => { x.also = t; })} groups={groups} ctx={ctx} ariaLabel="Also label traffic from" emptyText="None" />
          </Field>
        </Disclosure>
      </FieldGroup>
    </>
  );
}

/** When the recording ends: with the activity, or after a set time. */
function EndsField({ options: o, edit }: { options: Options; edit: (change: (o: Options) => void) => void }) {
  const set = o.duration_s != null && o.duration_s > 0;
  return (
    <div className="flex flex-wrap items-center gap-2 border-t border-border/70 pt-2">
      <FieldLabel tip={TIPS.ends}>Recording ends</FieldLabel>
      <Segmented
        label="Recording ends"
        value={set ? 'time' : 'activity'}
        onChange={(v) => edit((x) => { x.duration_s = v === 'time' ? x.duration_s || 300 : null; })}
        options={[{ value: 'activity', label: 'With the activity' }, { value: 'time', label: 'After' }]}
      />
      {set ? (
        <span className="flex items-center gap-1 text-2xs text-fg-muted">
          <NumberBox value={Math.round((o.duration_s ?? 300) / 6) / 10} min={0.1} step={1} width="w-14" onChange={(v) => edit((x) => { x.duration_s = Math.max(Math.round(v * 60), 1); })} label="Minutes" />
          min
        </span>
      ) : null}
    </div>
  );
}
