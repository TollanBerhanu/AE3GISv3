// A dataset recipe (pure): defaults, new items, what keeps it from recording,
// how long it plays, and its labels. The recipe is stored exactly as the
// backend takes it (api.DatasetRecipe), so recording sends it as it is.
import type * as api from '@/api/client';
import { generateId } from '@/lib/ids';
import type { DatasetBackground, DatasetCapture, DatasetLabel, DatasetOptions, DatasetRecipe, DatasetRule, DatasetStep } from '@/types/topology';

export type Recipe = DatasetRecipe;
export type BackgroundItem = DatasetBackground;
export type Step = DatasetStep;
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
};

export function defaultRecipe(name: string): Recipe {
  return {
    id: generateId('dataset'),
    name,
    notes: '',
    capture: [],
    background: [],
    steps: [],
    labels: [],
    default_label: DEFAULT_LABEL,
    rules: [],
    labeled: true,
    options: { ...DEFAULT_OPTIONS },
  };
}

/** A recipe as stored, with every field there (older, hand-made or agent-made ones may lack some). */
export function complete(r: Partial<Raw> & { id?: string; name?: string }): Recipe {
  const base = defaultRecipe(r.name ?? 'Dataset');
  return {
    ...base,
    ...r,
    id: r.id || base.id,
    notes: r.notes ?? '',
    labeled: r.labeled ?? true,
    default_label: r.default_label || DEFAULT_LABEL,
    capture: (r.capture ?? []).map((c) => ({ ...c, filter: c.filter ?? '', headers_only: c.headers_only ?? false, id: c.id || generateId('pt') })),
    background: (r.background ?? []).map((b) => ({ ...newBackground(b.kind), ...b, id: b.id || generateId('bg') }) as BackgroundItem),
    steps: (r.steps ?? []).map((x) => ({ ...newStep(x.kind), ...x, id: x.id || generateId('step') }) as Step),
    labels: (r.labels ?? []).map((l) => ({ ...l, color: l.color ?? '' })),
    rules: (r.rules ?? []).map((x) => ({ ...newRule(), ...x, id: x.id || generateId('rule') }) as Rule),
    options: { ...DEFAULT_OPTIONS, ...(r.options ?? {}) } as Options,
  };
}

export function newBackground(kind: BackgroundItem['kind'], near?: string): BackgroundItem {
  return { id: generateId('bg'), kind, node: near ?? '', command: '', every_s: 2, flows: [], label: '' };
}

export function newStep(kind: Step['kind'], near?: string): Step {
  return kind === 'wait'
    ? { id: generateId('step'), kind, node: '', command: '', seconds: 30, label: '', also_from: [] }
    : { id: generateId('step'), kind, node: near ?? '', command: '', seconds: null, label: '', also_from: [] };
}

export function newRule(label = ''): Rule {
  return { id: generateId('rule'), from_nodes: null, to_nodes: null, protocol: 'any', port: null, label };
}

/** The rules for what a lab says by itself (routing, multicast, IPv6 housekeeping). */
export function infrastructureRules(): Rule[] {
  return (['ospf', 'igmp', 'icmp6'] as const).map((protocol) => ({ ...newRule('infrastructure'), protocol }));
}

// ── labels ─────────────────────────────────────────────────────────

/** The labels in priority order: the listed ones, then any an item or rule uses. */
export function labelOrder(r: Pick<Recipe, 'labels' | 'background' | 'steps' | 'rules'>): string[] {
  const names = [
    ...r.labels.map((l) => l.name),
    ...r.background.map((b) => b.label),
    ...r.steps.map((s) => s.label),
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
  for (const x of [...r.background, ...r.steps, ...r.rules]) if (x.label === from) x.label = name;
}

/** How many items and rules use a label. */
export function labelUses(r: Recipe, label: string): number {
  return [...r.background, ...r.steps, ...r.rules].filter((x) => x.label === label).length;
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

export interface Problem { where: 'capture' | 'background' | 'steps' | 'labels' | 'options'; id?: string; text: string }

const RATE = /^\d+(\.\d+)?[KMGkmg]?$/;

export function backgroundProblem(b: BackgroundItem, ctx: RecipeContext): string | null {
  if (b.kind === 'traffic') {
    if (!b.flows.length) return 'Add a flow';
    for (const [i, f] of b.flows.entries()) {
      if (!ctx.nodes.has(f.client) || !ctx.nodes.has(f.server)) return `Flow ${i + 1}: pick both devices`;
      if (f.client === f.server) return `Flow ${i + 1} sends to itself`;
      if (f.bitrate && !RATE.test(f.bitrate.trim())) return `Flow ${i + 1}: a rate like 1M, 500K or 1G`;
    }
    return null;
  }
  if (!ctx.nodes.has(b.node)) return b.node ? 'Its device is gone from the topology' : 'Pick a device';
  if (!b.command.trim()) return 'Write the command';
  return null;
}

export function stepProblem(s: Step, ctx: RecipeContext): string | null {
  if (s.kind === 'wait') return s.seconds && s.seconds > 0 ? null : 'Say how long to wait';
  if (!ctx.nodes.has(s.node)) return s.node ? 'Its device is gone from the topology' : 'Pick a device';
  if (!s.command.trim()) return 'Write the command';
  if ((s.also_from ?? []).some((n) => !ctx.nodes.has(n))) return 'A device it also labels is gone';
  return null;
}

/** Everything that keeps the recipe from recording, in reading order. */
export function recipeProblems(r: Recipe, ctx: RecipeContext): Problem[] {
  const out: Problem[] = [];
  if (!r.capture.length) out.push({ where: 'capture', text: 'Pick where to record' });
  for (const c of r.capture) {
    const t = c.target;
    const ok = t.kind === 'link' ? ctx.connections.has(t.connection_id) : ctx.nodes.has(t.node_id);
    if (!ok) out.push({ where: 'capture', id: c.id, text: 'A capture point is gone from the topology' });
  }
  r.background.forEach((b, i) => {
    const text = backgroundProblem(b, ctx);
    if (text) out.push({ where: 'background', id: b.id, text: `Background ${i + 1}: ${text}` });
  });
  r.steps.forEach((s, i) => {
    const text = stepProblem(s, ctx);
    if (text) out.push({ where: 'steps', id: s.id, text: `Step ${i + 1}: ${text}` });
  });
  if (!r.steps.length && !(r.options.duration_s && r.options.duration_s > 0)) {
    out.push({ where: 'options', text: r.background.length ? 'Add a step, or set how long to record' : 'Add something to record: a step, or a duration' });
  }
  for (const rule of r.rules) {
    if (!rule.label.trim()) out.push({ where: 'labels', id: rule.id, text: 'A rule has no label' });
    if ([...(rule.from_nodes ?? []), ...(rule.to_nodes ?? [])].some((n) => !ctx.nodes.has(n))) {
      out.push({ where: 'labels', id: rule.id, text: 'A rule names a device that is gone' });
    }
  }
  if (!r.options.formats.length) out.push({ where: 'options', text: 'Pick at least one file format' });
  return out;
}

// ── duration ───────────────────────────────────────────────────────

export interface Segment { id: string; label: string; start: number; end: number; estimated: boolean }

/** The steps one after another (a command's length is a guess unless limited),
 *  and how long the activity lasts (a set duration overrides). */
export function estimate(r: Pick<Recipe, 'steps' | 'options'>): { segments: Segment[]; total: number } {
  let t = 0;
  const segments = r.steps.map((s) => {
    const fixed = s.kind === 'wait' || !!s.seconds;
    const length = fixed ? s.seconds ?? 0 : COMMAND_ESTIMATE_S;
    const seg = { id: s.id, label: s.label, start: t, end: t + length, estimated: !fixed };
    t += length;
    return seg;
  });
  const total = r.options.duration_s && r.options.duration_s > 0 ? r.options.duration_s : t;
  return { segments, total };
}

export function formatDuration(seconds: number): string {
  const s = Math.max(0, Math.round(seconds));
  if (s < 60) return `${s}s`;
  const m = Math.floor(s / 60);
  const rest = s % 60;
  if (m < 60) return rest ? `${m}m ${rest}s` : `${m}m`;
  return `${Math.floor(m / 60)}h ${m % 60}m`;
}

/** Steps from a scenario phase (its commands, in order). */
export function stepsFromPhase(phase: { executions: { containerId: string; script: string; args?: string[] }[] }): Step[] {
  const quote = (a: string) => (/^[\w./:=@%+-]+$/.test(a) ? a : `'${a.replace(/'/g, `'\\''`)}'`);
  return phase.executions.map((x) => ({
    ...newStep('command', x.containerId),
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
