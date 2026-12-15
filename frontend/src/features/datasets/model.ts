// A dataset recipe (pure): defaults, what is wrong with it, how its timeline
// plays out, and the request a recording sends. The backend checks everything
// again; this is what lets the editor say it first, in place.
import type * as api from '@/api/client';
import type {
  DatasetBlock, DatasetBlockKind, DatasetLabel, DatasetOutputs, DatasetPoint, DatasetRecipe, DatasetRule, DatasetTiming,
} from '@/types/topology';
import { generateId } from '@/lib/ids';

/** What a node is for the editor: enough to name and address it. */
export interface RecipeNode { id: string; name: string; ip?: string }

export interface RecipeContext {
  /** The topology's nodes. */
  nodes: ReadonlyMap<string, RecipeNode>;
  /** The topology's connection ids (link capture points). */
  connections: ReadonlySet<string>;
}

export const KINDS: Record<DatasetBlockKind, { label: string; hint: string; runs: DatasetTiming['run'][] }> = {
  command: { label: 'Command', hint: 'One command on a node', runs: ['done', 'for', 'until_end'] },
  loop: { label: 'Loop', hint: 'A command repeated on a node, e.g. polling', runs: ['until_end', 'for'] },
  steps: { label: 'Steps', hint: 'Commands in order (a scenario phase)', runs: ['done', 'for'] },
  traffic: { label: 'Traffic', hint: 'iperf3 flows between nodes', runs: ['for', 'until_end'] },
  wait: { label: 'Wait', hint: 'Nothing for a while (a baseline)', runs: ['for'] },
};

export const RUN_LABELS: Record<DatasetTiming['run'], string> = {
  done: 'until done',
  for: 'for',
  until_end: 'until the end',
};

export const LABEL_TEXT: Record<DatasetLabel, string> = { attack: 'Attack', benign: 'Benign', none: 'No label' };

/** What a block estimated as "until done" counts for in the timeline preview. */
export const DONE_ESTIMATE_S = 5;
const HEADERS_SNAPLEN = 128;

export const DEFAULT_OUTPUTS: DatasetOutputs = {
  flows: true,
  windows: true,
  counts: true,
  windowS: 1,
  formats: ['csv', 'parquet'],
  splt: 0,
  idleTimeoutS: 120,
  activeTimeoutS: 1800,
};

export function defaultRecipe(name: string): DatasetRecipe {
  return {
    id: generateId('dataset'),
    name,
    points: [],
    blocks: [],
    labeling: { enabled: true, rules: [], guardPreS: 0.5, guardPostS: 2 },
    outputs: { ...DEFAULT_OUTPUTS },
    warmupS: 3,
    tailS: 3,
    durationS: null,
  };
}

export function newBlock(kind: DatasetBlockKind, near?: { containerId?: string }): DatasetBlock {
  const base = { id: generateId('blk'), kind, label: 'none' as DatasetLabel };
  switch (kind) {
    case 'command':
      return { ...base, name: 'Command', timing: { start: 'after', run: 'done' }, containerId: near?.containerId ?? '', command: '' };
    case 'loop':
      return { ...base, name: 'Loop', timing: { start: 'after', run: 'until_end' }, containerId: near?.containerId ?? '', command: '', everyS: 2 };
    case 'steps':
      return { ...base, name: 'Steps', timing: { start: 'after', run: 'done' }, steps: [] };
    case 'traffic':
      return { ...base, name: 'Traffic', timing: { start: 'after', run: 'for', seconds: 30 }, flows: [] };
    case 'wait':
      return { ...base, name: 'Wait', timing: { start: 'after', run: 'for', seconds: 30 } };
  }
}

/** A new block for the inserter at `index`, on the node of the nearest block above. */
export function blockNear(kind: DatasetBlockKind, recipe: Pick<DatasetRecipe, 'blocks'>, index: number): DatasetBlock {
  const near = [...recipe.blocks.slice(0, index)].reverse().find((b) => b.containerId);
  return newBlock(kind, { containerId: near?.containerId });
}

/** Rules for the traffic a lab makes by itself (routing, multicast, IPv6
 *  housekeeping): benign. */
export function infrastructureRules(): DatasetRule[] {
  return (['ospf', 'igmp', 'icmp6'] as const).map((protocol) => ({
    id: generateId('rule'),
    label: 'benign',
    className: 'infrastructure',
    from: null,
    to: null,
    protocol,
    port: null,
  }));
}

// ── what a block runs on ────────────────────────────────────────────

export function blockNodes(b: DatasetBlock): string[] {
  switch (b.kind) {
    case 'command':
    case 'loop':
      return b.containerId ? [b.containerId] : [];
    case 'steps':
      return [...new Set((b.steps ?? []).map((s) => s.containerId).filter(Boolean))];
    case 'traffic':
      return [...new Set((b.flows ?? []).flatMap((f) => [f.client, f.server]).filter(Boolean))];
    case 'wait':
      return [];
  }
}

const PORT = /^(?:(tcp|udp|any)\s*\/\s*)?(\d{1,5})$/i;

/** "tcp/2404, 502" → [{protocol, port}]; null when something does not parse. */
export function parsePorts(text: string | undefined): { protocol: 'tcp' | 'udp' | 'any'; port: number }[] | null {
  const parts = (text ?? '').split(/[,\s]+/).map((p) => p.trim()).filter(Boolean);
  const out: { protocol: 'tcp' | 'udp' | 'any'; port: number }[] = [];
  for (const part of parts) {
    const m = PORT.exec(part);
    const port = m ? Number(m[2]) : NaN;
    if (!m || port > 65535) return null;
    out.push({ protocol: (m[1]?.toLowerCase() as 'tcp' | 'udp' | 'any' | undefined) ?? 'any', port });
  }
  return out;
}

const RATE = /^\d+(\.\d+)?[KMGkmg]?$/;

/** Why a block cannot run as written, or null. */
export function blockProblem(b: DatasetBlock, ctx: RecipeContext): string | null {
  const known = (id: string | undefined) => !!id && ctx.nodes.has(id);
  const t = b.timing;
  if (!KINDS[b.kind].runs.includes(t.run)) return `A ${KINDS[b.kind].label.toLowerCase()} block can't run ${RUN_LABELS[t.run]}`;
  if (t.run === 'for' && !(t.seconds && t.seconds > 0)) return 'Say for how many seconds';
  if (b.label !== 'none' && !b.className?.trim()) return 'Give the label a class (e.g. recon, scada-poll)';
  switch (b.kind) {
    case 'command':
    case 'loop':
      if (!known(b.containerId)) return b.containerId ? 'Its node is gone from the topology' : 'Pick a node';
      if (!b.command?.trim()) return 'Write the command';
      if (b.kind === 'loop' && !((b.everyS ?? 0) >= 0.1)) return 'Pause at least 0.1 s between runs';
      break;
    case 'steps': {
      const steps = b.steps ?? [];
      if (!steps.length) return 'Add a step, or load a scenario phase';
      const bad = steps.findIndex((s) => !known(s.containerId) || !s.command.trim());
      if (bad >= 0) return `Step ${bad + 1} needs a node and a command`;
      break;
    }
    case 'traffic': {
      const flows = b.flows ?? [];
      if (!flows.length) return 'Add a flow';
      for (const [i, f] of flows.entries()) {
        if (!known(f.client) || !known(f.server)) return `Flow ${i + 1} needs both ends`;
        if (f.client === f.server) return `Flow ${i + 1} sends to itself`;
        if (f.bitrate && !RATE.test(f.bitrate.trim())) return `Flow ${i + 1}: a rate like 1M, 500K or 1G`;
      }
      break;
    }
    case 'wait':
      break;
  }
  const att = b.attribution;
  if (att) {
    if (parsePorts(att.ports) === null) return 'Ports like tcp/2404, udp/53 or 502';
    if ((att.flows ?? []).some((f) => !known(f.from) || !known(f.to))) return 'A declared flow needs both ends';
  }
  return null;
}

export function pointProblem(p: DatasetPoint, ctx: RecipeContext): string | null {
  const t = p.target;
  if (t.kind === 'link') return ctx.connections.has(t.connection_id) ? null : 'This link is gone from the topology';
  return ctx.nodes.has(t.node_id) ? null : 'This node is gone from the topology';
}

export interface Problem { where: 'points' | 'blocks' | 'labeling' | 'recording'; id?: string; text: string }

/** Everything that keeps the recipe from recording, in reading order. */
export function recipeProblems(r: DatasetRecipe, ctx: RecipeContext): Problem[] {
  const out: Problem[] = [];
  if (!r.points.length) out.push({ where: 'points', text: 'Add a capture point' });
  for (const p of r.points) {
    const text = pointProblem(p, ctx);
    if (text) out.push({ where: 'points', id: p.id, text });
  }
  for (const b of r.blocks) {
    const text = blockProblem(b, ctx);
    if (text) out.push({ where: 'blocks', id: b.id, text: `${b.name || KINDS[b.kind].label}: ${text}` });
  }
  if (!r.blocks.some((b) => b.timing.run !== 'until_end') && !(r.durationS && r.durationS > 0)) {
    out.push({ where: 'recording', text: r.blocks.length ? 'Every block runs until the end: give the recording a duration' : 'Add a block, or give the recording a duration' });
  }
  if (r.labeling.enabled) {
    for (const rule of r.labeling.rules) {
      if (!rule.className?.trim()) out.push({ where: 'labeling', id: rule.id, text: 'Give each rule a class' });
      const nodes = [...(rule.from ?? []), ...(rule.to ?? [])];
      if (nodes.some((n) => !ctx.nodes.has(n))) out.push({ where: 'labeling', id: rule.id, text: 'A rule names a node that is gone' });
    }
  }
  return out;
}

// ── the timeline ────────────────────────────────────────────────────

export interface TimelineBar {
  id: string;
  name: string;
  kind: DatasetBlockKind;
  label: DatasetLabel;
  stage: number;
  /** Seconds since the activity started. */
  start: number;
  end: number;
  /** Runs until the recording ends. */
  open: boolean;
  /** "until done": its length is a guess. */
  estimated: boolean;
}

export interface TimelineEstimate { bars: TimelineBar[]; total: number; stages: number }

/** Blocks grouped into stages: a "with previous" block joins the stage before it. */
export function stagesOf<T extends { timing: Pick<DatasetTiming, 'start'> }>(blocks: readonly T[]): T[][] {
  const out: T[][] = [];
  for (const b of blocks) {
    if (out.length && b.timing.start === 'with') out[out.length - 1].push(b);
    else out.push([b]);
  }
  return out;
}

function guessLength(b: DatasetBlock): { length: number; estimated: boolean } {
  if (b.timing.run === 'for') return { length: Math.max(b.timing.seconds ?? 0, 0), estimated: false };
  if (b.timing.run === 'until_end') return { length: 0, estimated: false };
  const n = b.kind === 'steps' ? Math.max((b.steps ?? []).length, 1) : 1;
  return { length: n * DONE_ESTIMATE_S, estimated: true };
}

/** How the recipe plays (the backend's stage rules, with "until done" guessed):
 *  a stage starts when every finite block of the one before has ended; a block
 *  that runs until the end never holds the next stage back. */
export function estimateTimeline(r: Pick<DatasetRecipe, 'blocks' | 'durationS'>): TimelineEstimate {
  const bars: TimelineBar[] = [];
  let begin = 0;
  const stages = stagesOf(r.blocks);
  stages.forEach((stage, i) => {
    let release = begin;
    for (const b of stage) {
      const start = begin + Math.max(b.timing.offsetS ?? 0, 0);
      const { length, estimated } = guessLength(b);
      const open = b.timing.run === 'until_end';
      bars.push({ id: b.id, name: b.name, kind: b.kind, label: b.label, stage: i, start, end: start + length, open, estimated });
      release = Math.max(release, open ? start : start + length);
    }
    begin = release;
  });
  const total = r.durationS && r.durationS > 0 ? r.durationS : begin;
  for (const bar of bars) {
    if (bar.open) bar.end = Math.max(total, bar.start);
    bar.end = Math.min(bar.end, total);
    bar.start = Math.min(bar.start, total);
  }
  return { bars, total, stages: stages.length };
}

export function formatDuration(seconds: number): string {
  const s = Math.max(0, Math.round(seconds));
  if (s < 60) return `${s}s`;
  const m = Math.floor(s / 60);
  const rest = s % 60;
  if (m < 60) return rest ? `${m}m ${rest}s` : `${m}m`;
  return `${Math.floor(m / 60)}h ${m % 60}m`;
}

/** Classes already used in the recipe (suggestions for a new one). */
export function classesOf(r: DatasetRecipe): string[] {
  const all = [...r.blocks.map((b) => b.className), ...r.labeling.rules.map((x) => x.className)];
  return [...new Set(all.map((c) => c?.trim()).filter((c): c is string => !!c))].sort();
}

// ── the request ─────────────────────────────────────────────────────

/** "IEC-104 open breaker" → "iec-104-open-breaker" (ids in the dataset's columns read as names). */
function slug(text: string): string {
  return text.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '');
}

/** A block's id in the dataset (``label_blocks``, the README): its position and name. */
export function blockKey(b: Pick<DatasetBlock, 'name' | 'kind'>, index: number): string {
  return `b${index + 1}-${slug(b.name) || b.kind}`.slice(0, 40).replace(/-+$/, '');
}

function pointRequest(p: DatasetPoint, index: number): api.DatasetRecordingRequest['points'][number] {
  return { id: `p${index + 1}`, target: p.target, filter: (p.filter ?? '').trim(), snaplen: p.headersOnly ? HEADERS_SNAPLEN : 0 };
}

function blockRequest(b: DatasetBlock, index: number): NonNullable<api.DatasetRecordingRequest['blocks']>[number] {
  const att = b.attribution ?? {};
  const t = b.timing;
  return {
    id: blockKey(b, index),
    name: b.name.trim(),
    kind: b.kind,
    timing: { start: t.start, offset_s: t.offsetS ?? 0, run: t.run, seconds: t.run === 'for' ? t.seconds ?? null : null },
    label: b.label,
    class_name: b.label === 'none' ? '' : (b.className ?? '').trim(),
    attribution: {
      origins: att.origins?.length ? att.origins : null,
      scope: att.scope ?? 'initiated',
      targets: att.targets ?? [],
      ports: parsePorts(att.ports) ?? [],
      flows: (att.flows ?? []).map((f) => ({ from_node: f.from, to_node: f.to, protocol: f.protocol, port: f.port ?? null })),
    },
    node: b.kind === 'command' || b.kind === 'loop' ? b.containerId ?? '' : '',
    command: b.kind === 'command' || b.kind === 'loop' ? (b.command ?? '').trim() : '',
    every_s: b.kind === 'loop' ? b.everyS ?? 1 : 1,
    steps: b.kind === 'steps' ? (b.steps ?? []).map((s) => ({ node: s.containerId, script: s.command.trim(), args: [] })) : [],
    phase_name: b.phaseName ?? '',
    flows:
      b.kind === 'traffic'
        ? (b.flows ?? []).map((f) => ({
            generator: 'iperf3' as const,
            id: f.id.replace(/[^A-Za-z0-9_-]/g, '').slice(-32) || 'f',
            client: f.client,
            server: f.server,
            protocol: f.protocol,
            bitrate: f.bitrate?.trim() || null,
            parallel: 1,
            direction: 'forward' as const,
            omit_s: 0,
          }))
        : [],
  };
}

function ruleRequest(r: DatasetRule, index: number): NonNullable<NonNullable<api.DatasetRecordingRequest['labeling']>['rules']>[number] {
  return {
    id: `r${index + 1}${r.className?.trim() ? `-${slug(r.className)}` : ''}`.slice(0, 40),
    label: r.label,
    class_name: (r.className ?? '').trim(),
    from_nodes: r.from?.length ? r.from : null,
    to_nodes: r.to?.length ? r.to : null,
    protocol: r.protocol,
    port: r.port ?? null,
    either_direction: true,
  };
}

export function labelingRequest(l: DatasetRecipe['labeling']): NonNullable<api.DatasetRecordingRequest['labeling']> {
  return {
    enabled: l.enabled,
    rules: l.rules.map((r, i) => ruleRequest(r, i)),
    guard_pre_s: l.guardPreS ?? 0.5,
    guard_post_s: l.guardPostS ?? 2,
  };
}

export function outputsRequest(o: DatasetOutputs): NonNullable<api.DatasetRecordingRequest['outputs']> {
  return {
    flows: o.flows,
    windows: o.windows,
    counts: o.counts,
    window_s: o.windowS,
    formats: o.formats.length ? o.formats : ['csv'],
    flow_options: {
      statistical: true,
      splt: o.splt ?? 0,
      idle_timeout_s: o.idleTimeoutS ?? 120,
      active_timeout_s: o.activeTimeoutS ?? 1800,
    },
  };
}

export function toRecordingRequest(r: DatasetRecipe): api.DatasetRecordingRequest {
  return {
    recipe_id: r.id,
    name: r.name.trim() || 'Dataset',
    notes: r.notes ?? '',
    points: r.points.map((p, i) => pointRequest(p, i)),
    blocks: r.blocks.map((b, i) => blockRequest(b, i)),
    warmup_s: r.warmupS ?? 3,
    tail_s: r.tailS ?? 3,
    duration_s: r.durationS && r.durationS > 0 ? r.durationS : null,
    labeling: labelingRequest(r.labeling),
    outputs: outputsRequest(r.outputs),
    auto_build: true,
  };
}
