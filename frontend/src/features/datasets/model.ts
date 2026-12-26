// A dataset recipe (pure): defaults, new items, what keeps it from recording,
// how long it plays, and its labels. The recipe is stored exactly as the
// backend takes it (api.DatasetRecipe), so recording sends it as it is.
import type * as api from '@/api/client';
import { generateId } from '@/lib/ids';
import type {
  DatasetActivity, DatasetBackground, DatasetCapture, DatasetLabel, DatasetOptions, DatasetRecipe, DatasetRule, DatasetStep, DatasetTargets, TopologyData,
} from '@/types/topology';
import {
  completeGroup, devicesOf, fromCapture, groupColor, groupMembers, groupPoints, groupProblem, hasTargets, linksOf, targetDevices,
  type Device, type Group, type Link,
} from './groups';

export type Recipe = DatasetRecipe;
export type Activity = DatasetActivity;
export type Targets = DatasetTargets;
export type Rule = DatasetRule;
export type Capture = DatasetCapture;
export type Label = DatasetLabel;
export type Options = DatasetOptions;
type Raw = api.DatasetRecipe;

/** What a node is for the editor: enough to name and address it. */
export interface RecipeNode { id: string; name: string; ip?: string }

export interface RecipeContext {
  nodes: ReadonlyMap<string, RecipeNode>;
  /** The topology's (or deployed lab's) link ids. */
  connections: ReadonlySet<string>;
  topology: TopologyData;
  devices: readonly Device[];
  /** The deployed lab's links, else the topology's (capture points). */
  links: readonly Link[];
}

/** Each group's devices and capture points, in the recipe's order. */
export interface GroupView { group: Group; members: string[]; points: ReturnType<typeof groupPoints>; problem: string | null }

export function groupViews(r: Pick<Recipe, 'groups'>, ctx: Pick<RecipeContext, 'topology' | 'devices' | 'links'>): GroupView[] {
  return r.groups.map((group) => {
    const members = groupMembers(group, ctx.devices, ctx.topology);
    const points = groupPoints(group, members, ctx.links, ctx.devices);
    return { group, members, points, problem: groupProblem(group, members, points, r.groups, ctx.topology) };
  });
}

export const DEFAULT_LABEL = 'unlabeled';
/** What an unfinished command is guessed to take, for the duration estimate. */
export const COMMAND_ESTIMATE_S = 5;
const PALETTE = 6; // --chart-1 … --chart-6, defined by every theme

export const DEFAULT_OPTIONS: Options = {
  warmup_s: 3,
  tail_s: 3,
  duration_s: null,
  window_s: 1,
  flows: true,
  windows: true,
  counts: true,
  formats: ['csv', 'parquet'],
  idle_timeout_s: 120,
  splt: 0,
  chunk_minutes: 30,
};

export function defaultRecipe(name: string): Recipe {
  return {
    id: generateId('dataset'),
    name,
    notes: '',
    groups: [],
    capture: [],
    activity: [],
    background: [],
    steps: [],
    labels: [],
    default_label: DEFAULT_LABEL,
    rules: [],
    labeled: true,
    options: { ...DEFAULT_OPTIONS },
  };
}

export function emptyTargets(): Targets {
  return { nodes: [], groups: [], subnets: [] };
}

function completeTargets(t: Partial<Targets> | null | undefined): Targets {
  return { nodes: [...(t?.nodes ?? [])], groups: [...(t?.groups ?? [])], subnets: [...(t?.subnets ?? [])] };
}

/** A new timeline item: a command or traffic (on `near` when given), or a wait. */
export function newActivity(kind: Activity['kind'], near?: string): Activity {
  return {
    id: generateId('act'),
    kind,
    on: { ...emptyTargets(), nodes: near && kind !== 'wait' ? [near] : [] },
    to: emptyTargets(),
    command: '',
    repeat_s: null,
    start: 'after',
    stop: kind === 'command' ? 'exit' : kind === 'wait' ? 'after' : 'end',
    seconds: kind === 'wait' ? 30 : null,
    protocol: 'tcp',
    bitrate: '1M',
    service: 'web',
    pace: 'normal',
    seed: 1,
    label: '',
    also: emptyTargets(),
  };
}

/** Whether an item sends from devices to devices (iperf3 or everyday traffic). */
const sends = (a: Activity) => a.kind === 'traffic' || a.kind === 'everyday';

function completeActivity(a: Partial<Activity>): Activity {
  const base = newActivity(a.kind ?? 'command');
  return {
    ...base,
    ...a,
    id: a.id || base.id,
    on: completeTargets(a.on),
    to: completeTargets(a.to),
    also: completeTargets(a.also),
  } as Activity;
}

/** An older recipe's background (everything from the start to the end) and
 *  steps (one after another) as timeline items (as the backend reads them). */
export function fromLegacy(background: readonly Partial<DatasetBackground>[], steps: readonly Partial<DatasetStep>[]): Activity[] {
  const out: Activity[] = [];
  background.forEach((b, i) => {
    const start: Activity['start'] = i ? 'with' : 'after';
    const on = b.group ? { ...emptyTargets(), groups: [b.group] } : { ...emptyTargets(), nodes: b.node ? [b.node] : [] };
    const to = b.to_group ? { ...emptyTargets(), groups: [b.to_group] } : emptyTargets();
    const base = { ...newActivity('command'), id: b.id || generateId('act'), on, to, start, stop: 'end' as const, label: b.label ?? '' };
    if (b.kind === 'traffic' && !b.group) {
      (b.flows ?? []).forEach((f, j) => {
        out.push({
          ...base,
          id: j ? generateId('act') : base.id,
          kind: 'traffic',
          start: j ? 'with' : start,
          on: { ...emptyTargets(), nodes: f.client ? [f.client] : [] },
          to: { ...emptyTargets(), nodes: f.server ? [f.server] : [] },
          protocol: f.protocol === 'udp' ? 'udp' : 'tcp',
          bitrate: f.bitrate || '1M',
        });
      });
    } else if (b.kind === 'traffic') {
      out.push({ ...base, kind: 'traffic', protocol: b.protocol ?? 'tcp', bitrate: b.bitrate || '1M' });
    } else {
      out.push({ ...base, command: b.command ?? '', repeat_s: b.kind === 'repeat' ? b.every_s ?? 2 : null });
    }
  });
  for (const st of steps) {
    if (st.kind === 'wait') {
      out.push({ ...newActivity('wait'), id: st.id || generateId('act'), seconds: st.seconds ?? 30, label: st.label ?? '' });
    } else {
      out.push({
        ...newActivity('command', st.node || undefined),
        id: st.id || generateId('act'),
        command: st.command ?? '',
        stop: st.seconds ? 'after' : 'exit',
        seconds: st.seconds ?? null,
        label: st.label ?? '',
        also: { ...emptyTargets(), nodes: [...(st.also_from ?? [])] },
      });
    }
  }
  return out;
}

/** A recipe as stored, with every field there (older, hand-made or agent-made
 *  ones may lack some; an older one's capture points become groups, its
 *  background and steps a timeline, its rules' node lists rule sides). */
export function complete(r: Partial<Raw> & { id?: string; name?: string }): Recipe {
  const base = defaultRecipe(r.name ?? 'Dataset');
  const capture = (r.capture ?? []).map((c) => ({ ...c, filter: c.filter ?? '', headers_only: c.headers_only ?? false, id: c.id || generateId('pt') }));
  const groups = r.groups?.length ? r.groups.map((g, i) => completeGroup(g as Partial<Group>, i)) : fromCapture(capture);
  const activity = r.activity?.length
    ? r.activity.map((a) => completeActivity(a as Partial<Activity>))
    : fromLegacy((r.background ?? []) as Partial<DatasetBackground>[], (r.steps ?? []) as Partial<DatasetStep>[]);
  return {
    ...base,
    ...r,
    id: r.id || base.id,
    notes: r.notes ?? '',
    labeled: r.labeled ?? true,
    default_label: r.default_label || DEFAULT_LABEL,
    groups,
    capture: [],
    activity,
    background: [],
    steps: [],
    labels: (r.labels ?? []).map((l) => ({ ...l, color: l.color ?? '' })),
    rules: (r.rules ?? []).map((x) => completeRule(x as Partial<Rule>)),
    options: { ...DEFAULT_OPTIONS, ...(r.options ?? {}) } as Options,
  };
}

function completeRule(x: Partial<Rule>): Rule {
  const a = completeTargets(x.a);
  const b = completeTargets(x.b);
  if (!hasTargets(a) && x.from_nodes?.length) a.nodes = [...x.from_nodes];
  if (!hasTargets(b) && x.to_nodes?.length) b.nodes = [...x.to_nodes];
  return { ...newRule(), ...x, id: x.id || generateId('rule'), a, b, from_nodes: null, to_nodes: null } as Rule;
}

/** What the canvas marks for an open group: its members in the group's
 *  colour, and the links it captures on. */
export interface GroupMarks { nodes: Map<string, { color: string; label: string }>; links: Map<string, string> }

export function groupMarks(t: TopologyData, recipeId: string, groupId: string, deployed: api.DeployedInterfaces | null = null): GroupMarks | undefined {
  const stored = t.datasets?.find((r) => r.id === recipeId);
  if (!stored) return undefined;
  const r = complete(stored);
  const g = r.groups.find((x) => x.id === groupId);
  if (!g) return undefined;
  const color = groupColor(r.groups, g.id);
  const mark = { color, label: g.name };
  const devices = devicesOf(t);
  const members = groupMembers(g, devices, t);
  const points = groupPoints(g, members, linksOf(t, deployed), devices);
  return {
    nodes: new Map(members.map((id) => [id, mark])),
    links: new Map(points.filter((p) => p.link).map((p) => [p.link, color])),
  };
}

export function newRule(label = ''): Rule {
  return { id: generateId('rule'), a: emptyTargets(), b: emptyTargets(), from_nodes: null, to_nodes: null, protocol: 'any', port: null, label };
}

/** The rules for what a lab says by itself (routing, multicast, IPv6 housekeeping). */
export function infrastructureRules(): Rule[] {
  return (['ospf', 'igmp', 'icmp6'] as const).map((protocol) => ({ ...newRule('infrastructure'), protocol }));
}

// ── labels ─────────────────────────────────────────────────────────

/** The labels in priority order: the listed ones, then any an item or rule uses. */
export function labelOrder(r: Pick<Recipe, 'labels' | 'activity' | 'rules'>): string[] {
  const names = [
    ...r.labels.map((l) => l.name),
    ...r.activity.map((a) => a.label),
    ...r.rules.map((x) => x.label),
  ];
  return [...new Set(names.map((n) => n.trim()).filter(Boolean))];
}

/** A label's colour: by its place in the list (the default label is muted). */
export function labelColor(order: readonly string[], label: string, defaultLabel?: string): string {
  if (!label || label === defaultLabel) return 'var(--fg-subtle)';
  const i = order.indexOf(label);
  return i < 0 ? 'var(--fg-subtle)' : `var(--chart-${(i % PALETTE) + 1})`;
}

/** Add a label to the list if it is new (an item picked or typed it). */
export function ensureLabel(r: Recipe, label: string): void {
  const name = label.trim();
  if (name && name !== r.default_label && !r.labels.some((l) => l.name === name)) r.labels.push({ name, color: '' });
}

/** Rename a label everywhere it is used. */
export function renameLabel(r: Recipe, from: string, to: string): void {
  const name = to.trim();
  if (!name || name === from) return;
  for (const l of r.labels) if (l.name === from) l.name = name;
  for (const x of [...r.activity, ...r.rules]) if (x.label === from) x.label = name;
}

/** How many items and rules use a label. */
export function labelUses(r: Recipe, label: string): number {
  return [...r.activity, ...r.rules].filter((x) => x.label === label).length;
}

/** Take a label off the list, the items and the rules. */
export function removeLabel(r: Recipe, name: string): void {
  r.labels = r.labels.filter((l) => l.name !== name);
  for (const x of r.activity) if (x.label === name) x.label = '';
  r.rules = r.rules.filter((x) => x.label !== name);
}

/** Move a label up or down: the list is written out whole, so labels only used by items join it. */
export function moveLabel(r: Recipe, i: number, d: number): void {
  const next = labelOrder(r);
  if (i + d < 0 || i + d >= next.length) return;
  [next[i], next[i + d]] = [next[i + d], next[i]];
  const colors = new Map(r.labels.map((l) => [l.name, l.color ?? '']));
  r.labels = next.map((name) => ({ name, color: colors.get(name) ?? '' }));
}

// ── ssh: a step that drives another host ───────────────────────────

/** Hosts a command line reaches with ssh (mirrors the backend's ssh_hosts). */
export function sshHosts(command: string): string[] {
  const words = command.match(/'[^']*'|"[^"]*"|\S+/g) ?? [];
  const valueOpts = new Set('bcDEeFIiJLlmOoPpQRSWw');
  const hosts: string[] = [];
  for (let i = 0; i < words.length; i++) {
    if (words[i].split('/').pop() !== 'ssh') continue;
    let j = i + 1;
    while (j < words.length && words[j].startsWith('-')) {
      if (words[j].length === 2 && valueOpts.has(words[j][1])) j++;
      j++;
    }
    if (j < words.length) {
      const host = words[j].replace(/^ssh:\/\//, '').split('@').pop()!.split(':')[0];
      if (host && !/^['"]/.test(host)) hosts.push(host);
    }
    i = j;
  }
  return [...new Set(hosts)];
}

/** The nodes a command reaches over ssh, by address or name. */
export function sshNodes(command: string, nodes: ReadonlyMap<string, RecipeNode>): RecipeNode[] {
  const out: RecipeNode[] = [];
  for (const host of sshHosts(command)) {
    const h = host.toLowerCase();
    const hit = [...nodes.values()].find((n) => n.ip?.split('/')[0] === host || n.name.toLowerCase() === h || n.id === host);
    if (hit && !out.includes(hit)) out.push(hit);
  }
  return out;
}

// ── problems ───────────────────────────────────────────────────────

export interface Problem { where: 'capture' | 'activity' | 'labels' | 'options'; id?: string; text: string }

const RATE = /^\d+(\.\d+)?[KMGkmg]?$/;

/** A target set naming something no longer there, else null. */
export function targetsProblem(t: Targets, ctx: RecipeContext, groups: readonly Group[]): string | null {
  if (t.nodes.some((n) => !ctx.nodes.has(n))) return 'Device removed';
  if (t.groups.some((g) => !groups.some((x) => x.id === g))) return 'Group removed';
  const subnets = new Set(ctx.topology.sites.flatMap((s) => s.subnets.map((x) => x.id)));
  if (t.subnets.some((x) => !subnets.has(x))) return 'Subnet removed';
  return null;
}

/** Whether an item ends by itself (else it runs until it is stopped or the end). */
export function endsByItself(a: Activity): boolean {
  if (a.kind === 'wait' || a.stop === 'after') return true;
  return a.kind === 'command' && a.stop === 'exit' && !a.repeat_s;
}

export function activityProblem(a: Activity, ctx: RecipeContext, groups: readonly Group[] = []): string | null {
  if (a.kind === 'wait') return a.seconds && a.seconds > 0 ? null : 'No duration';
  const on = sends(a) ? 'No senders' : 'No device';
  if (!hasTargets(a.on)) return on;
  const bad = targetsProblem(a.on, ctx, groups) ?? targetsProblem(a.to, ctx, groups) ?? targetsProblem(a.also, ctx, groups);
  if (bad) return bad;
  if (!targetDevices(a.on, groups, ctx.devices, ctx.topology).length) return sends(a) ? 'No senders' : 'No devices';
  if (sends(a)) {
    if (!hasTargets(a.to)) return 'No receivers';
    if (a.kind === 'traffic' && a.bitrate && !RATE.test(a.bitrate.trim())) return 'Invalid rate (e.g. 1M, 500K)';
  } else {
    if (!a.command.trim()) return 'No command';
    if (usesTarget(a.command) && !hasTargets(a.to)) return '{target} needs targets';
  }
  if (a.stop === 'after' && !(a.seconds && a.seconds > 0)) return 'No duration';
  return null;
}

/** Everything that keeps the recipe from recording, in reading order. */
export function recipeProblems(r: Recipe, ctx: RecipeContext, views: readonly GroupView[] = groupViews(r, ctx)): Problem[] {
  const out: Problem[] = [];
  if (!r.groups.length) out.push({ where: 'capture', text: 'No capture groups' });
  for (const v of views) {
    if (v.problem) out.push({ where: 'capture', id: v.group.id, text: `${v.group.name || 'Group'}: ${v.problem}` });
  }
  r.activity.forEach((a, i) => {
    const text = activityProblem(a, ctx, r.groups);
    if (text) out.push({ where: 'activity', id: a.id, text: `Activity ${i + 1}: ${text}` });
  });
  if (!r.activity.some(endsByItself) && !(r.options.duration_s && r.options.duration_s > 0)) {
    out.push({ where: 'options', text: 'Nothing ends by itself: set how long to record' });
  }
  for (const rule of r.rules) {
    if (!rule.label.trim()) out.push({ where: 'labels', id: rule.id, text: 'Rule without a label' });
    const bad = targetsProblem(rule.a, ctx, r.groups) ?? targetsProblem(rule.b, ctx, r.groups);
    if (bad) out.push({ where: 'labels', id: rule.id, text: `Rule: ${bad.toLowerCase()}` });
  }
  if (!r.options.formats.length) out.push({ where: 'options', text: 'No output format' });
  return out;
}

// ── the timeline ───────────────────────────────────────────────────

/** How an item runs on the backend's time axis. */
export function runOf(a: Activity): 'done' | 'for' | 'until_end' {
  if (a.kind === 'wait' || a.stop === 'after') return 'for';
  if (a.stop === 'end' || sends(a) || a.repeat_s) return 'until_end';
  return 'done';
}

/** Whether a command uses a target's address: `{target}`, or `{to}`, its older name. */
export function usesTarget(command: string): boolean {
  return command.includes('{target}') || command.includes('{to}');
}

/** When each item runs, in words: "from the start · every 2s · until the
 *  recording ends", "after #3 · until it exits", "with #1 · stops after 30s".
 *  An item "after the previous one" waits for the items before it that end by
 *  themselves (as `planBlocks` stages them), so one placed after items that run
 *  until the end starts with them. */
export function activityTimings(items: readonly Activity[]): string[] {
  let anchor = 'from the start';
  let holders: number[] = [];
  return items.map((a, i) => {
    let start: string;
    if (i > 0 && a.start === 'with') {
      start = `with #${i}`;
    } else {
      if (i > 0 && holders.length) {
        anchor = holders.length === 1 ? `after #${holders[0] + 1}` : `after #${holders[0] + 1}–#${holders[holders.length - 1] + 1}`;
        holders = [];
      }
      start = anchor;
    }
    const run = runOf(a);
    if (run !== 'until_end') holders.push(i);
    if (a.kind === 'wait') return `${start} · for ${formatDuration(a.seconds ?? 0)}`;
    const parts = [start];
    if (a.kind === 'command' && a.repeat_s) parts.push(`every ${formatDuration(a.repeat_s)}`);
    parts.push(run === 'for' ? `stops after ${formatDuration(a.seconds ?? 0)}` : run === 'until_end' ? 'until the recording ends' : 'until it exits');
    return parts.join(' · ');
  });
}

/** An item in a few words, for the timeline: "attacker · nmap", "Wait 30s",
 *  "ws-1 → web". */
export function itemTitle(a: Activity, describe: (t: Targets) => string): string {
  if (a.kind === 'wait') return `Wait ${formatDuration(a.seconds ?? 0)}`;
  if (sends(a)) return `${describe(a.on)} → ${describe(a.to)}`;
  return `${describe(a.on)} · ${programOf(a.command)}`;
}

/** The program a command line runs: "sudo nmap -T4 x" → "nmap". */
export function programOf(command: string): string {
  const word = command.trim().split(/\s+/).find((w) => !['sudo', 'env', 'timeout', 'nohup'].includes(w) && !/^\d+$/.test(w) && !w.includes('=')) ?? '';
  return word.split('/').pop() || '…';
}

/** A recorded block in the panel's words ("2. Clients · curl", "3. Wait 20s");
 *  a recording made before blocks said where and what keeps the backend's name. */
export function blockTitle(b: RecordedBlock, i: number): string {
  if (b.kind === 'wait' && b.timing?.seconds) return `${i + 1}. Wait ${formatDuration(b.timing.seconds)}`;
  if (!b.who) return `${i + 1}. ${b.name}`;
  return b.kind === 'traffic' ? `${i + 1}. ${b.who}` : `${i + 1}. ${b.who} · ${programOf(b.shown ?? '')}`;
}

/** The items as the blocks a recording plays (mirrors the backend's expand). */
export function activityBlocks(r: Pick<Recipe, 'activity'>, name: (a: Activity, i: number) => string = (_a, i) => `${i + 1}`): RecordedBlock[] {
  return r.activity.map((a, i) => {
    const run = runOf(a);
    return {
      id: a.id,
      name: name(a, i),
      kind: a.kind,
      label: a.label,
      timing: { start: i && a.start === 'with' ? 'with' : 'after', offset_s: 0, run, seconds: run === 'for' ? a.seconds ?? 0 : null },
    };
  });
}

/** How long the activity plays (a set duration overrides). */
export function activityTotal(r: Pick<Recipe, 'activity' | 'options'>): number {
  return planBlocks(activityBlocks(r), r.options.duration_s).total;
}

export function formatDuration(seconds: number): string {
  const s = Math.max(0, Math.round(seconds));
  if (s < 60) return `${s}s`;
  const m = Math.floor(s / 60);
  const rest = s % 60;
  if (m < 60) return rest ? `${m}m ${rest}s` : `${m}m`;
  return `${Math.floor(m / 60)}h ${m % 60}m`;
}

/** Items from a scenario phase (its commands, in order). */
export function activityFromPhase(phase: { executions: { containerId: string; script: string; args?: string[] }[] }): Activity[] {
  const quote = (a: string) => (/^[\w./:=@%+-]+$/.test(a) ? a : `'${a.replace(/'/g, `'\\''`)}'`);
  return phase.executions.map((x) => ({
    ...newActivity('command', x.containerId),
    command: [x.script, ...(x.args ?? []).map(quote)].join(' ').trim(),
  }));
}

// ── a recording's blocks on a time axis ────────────────────────────

/** A block as a recording stores it (the backend's expanded form). */
export interface RecordedBlock {
  id: string;
  name: string;
  kind: string;
  label?: string;
  nodes?: string[];
  /** Where it ran ("Clients", "ws-1 → web") and what, as typed (recordings made since these were added). */
  who?: string;
  shown?: string;
  timing?: { start?: 'after' | 'with'; offset_s?: number; run?: 'done' | 'for' | 'until_end'; seconds?: number | null };
}

export interface TimelineBar { id: string; name: string; label: string; start: number; end: number; open: boolean; estimated: boolean }

/** The planned timeline (mirrors the backend's stages: a stage begins once
 *  the previous one's finite blocks have ended; "until the end" blocks never
 *  hold it back). Seconds from the start of the activity. */
export function planBlocks(blocks: readonly RecordedBlock[], durationS?: number | null): { bars: TimelineBar[]; total: number } {
  const bars: TimelineBar[] = [];
  let stageStart = 0;
  let stageEnd = 0;
  blocks.forEach((b, i) => {
    const t = b.timing ?? {};
    if (i > 0 && (t.start ?? 'after') === 'after') {
      stageStart = stageEnd;
      stageEnd = stageStart;
    }
    const start = stageStart + (t.offset_s ?? 0);
    const run = t.run ?? 'done';
    const length = run === 'for' ? t.seconds ?? 0 : run === 'done' ? COMMAND_ESTIMATE_S : 0;
    const bar = { id: b.id, name: b.name, label: b.label ?? '', start, end: start + length, open: run === 'until_end', estimated: run === 'done' };
    if (!bar.open) stageEnd = Math.max(stageEnd, bar.end);
    stageEnd = Math.max(stageEnd, start);
    bars.push(bar);
  });
  const total = durationS && durationS > 0 ? durationS : Math.max(stageEnd, 0);
  for (const b of bars) if (b.open) b.end = Math.max(total, b.start);
  return { bars, total };
}
