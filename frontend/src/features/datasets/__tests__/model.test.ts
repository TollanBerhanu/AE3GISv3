import { describe, expect, it } from 'vitest';
import type { DatasetBlock, DatasetRecipe } from '@/types/topology';
import {
  blockNear, blockProblem, defaultRecipe, estimateTimeline, infrastructureRules, newBlock, parsePorts, recipeProblems, stagesOf,
  toRecordingRequest, type RecipeContext,
} from '../model';

const ctx: RecipeContext = {
  nodes: new Map([
    ['attacker', { id: 'attacker', name: 'attacker', ip: '10.0.5.10' }],
    ['historian', { id: 'historian', name: 'historian', ip: '10.0.5.20' }],
    ['plc', { id: 'plc', name: 'plc', ip: '10.0.3.50' }],
    ['hmi', { id: 'hmi', name: 'hmi', ip: '10.0.3.30' }],
  ]),
  connections: new Set(['c1']),
};

function block(kind: DatasetBlock['kind'], patch: Partial<DatasetBlock> = {}): DatasetBlock {
  return { ...newBlock(kind), ...patch, timing: { ...newBlock(kind).timing, ...(patch.timing ?? {}) } };
}

/** Scenario B, as a researcher would write it. */
function scenarioB(): DatasetRecipe {
  const r = defaultRecipe('Scenario B');
  r.points = [{ id: 'pt1', target: { kind: 'link', connection_id: 'c1' }, filter: 'not port 22', headersOnly: true }];
  r.blocks = [
    block('loop', { id: 'poll', name: 'HMI polling', containerId: 'hmi', command: 'poll plc', everyS: 2, label: 'benign', className: 'scada-poll', timing: { start: 'after', run: 'until_end' } }),
    block('wait', { id: 'base', name: 'Baseline', timing: { start: 'with', run: 'for', seconds: 60 } }),
    block('command', { id: 'scan', name: 'Scan', containerId: 'attacker', command: 'nmap -sn 10.0.5.0/24', label: 'attack', className: 'recon', timing: { start: 'after', run: 'done' } }),
    block('command', {
      id: 'write', name: 'Open breaker', containerId: 'attacker', command: "ssh root@10.0.5.20 'c104 open'", label: 'attack', className: 'control',
      timing: { start: 'after', run: 'done', offsetS: 5 },
      attribution: { flows: [{ id: 'd1', from: 'historian', to: 'plc', protocol: 'tcp', port: 2404 }], ports: '' },
    }),
    block('traffic', { id: 'bulk', name: 'Bulk', flows: [{ id: 'f1', client: 'hmi', server: 'historian', protocol: 'udp', bitrate: '1M' }], label: 'benign', className: 'bulk', timing: { start: 'with', run: 'for', seconds: 30 } }),
  ];
  r.labeling.rules = infrastructureRules();
  return r;
}

describe('dataset recipe model', () => {
  it('groups blocks into stages', () => {
    expect(stagesOf(scenarioB().blocks).map((s) => s.map((b) => b.id))).toEqual([['poll', 'base'], ['scan'], ['write', 'bulk']]);
  });

  it('estimates the timeline the way the backend plays it', () => {
    const { bars, total, stages } = estimateTimeline(scenarioB());
    const at = Object.fromEntries(bars.map((b) => [b.id, b]));
    expect(stages).toBe(3);
    // Polling never holds the next stage; the 60 s baseline does.
    expect(at.base).toMatchObject({ start: 0, end: 60 });
    expect(at.scan).toMatchObject({ start: 60, end: 65, estimated: true });
    // "+5 s" counts from its stage's start; the traffic runs with it.
    expect(at.write).toMatchObject({ start: 70, end: 75 });
    expect(at.bulk).toMatchObject({ start: 65, end: 95 });
    expect(total).toBe(95);
    expect(at.poll).toMatchObject({ start: 0, end: 95, open: true });
    // A fixed duration cuts everything at it.
    const cut = estimateTimeline({ ...scenarioB(), durationS: 80 });
    expect(cut.total).toBe(80);
    expect(cut.bars.find((b) => b.id === 'bulk')!.end).toBe(80);
  });

  it('says what keeps a recipe from recording', () => {
    expect(recipeProblems(scenarioB(), ctx)).toEqual([]);
    const r = scenarioB();
    r.points = [];
    r.blocks[2].containerId = 'ghost';
    r.blocks[3].className = '';
    r.blocks[4].flows![0].bitrate = 'fast';
    const texts = recipeProblems(r, ctx).map((p) => p.text);
    expect(texts).toEqual([
      'Add a capture point',
      'Scan: Its node is gone from the topology',
      'Open breaker: Give the label a class (e.g. recon, scada-poll)',
      'Bulk: Flow 1: a rate like 1M, 500K or 1G',
    ]);
    const onlyLoops = defaultRecipe('x');
    onlyLoops.points = scenarioB().points;
    onlyLoops.blocks = [scenarioB().blocks[0]];
    expect(recipeProblems(onlyLoops, ctx).map((p) => p.where)).toEqual(['recording']);
    expect(recipeProblems({ ...onlyLoops, durationS: 120 }, ctx)).toEqual([]);
  });

  it('checks a block on its own', () => {
    expect(blockProblem(block('loop', { containerId: 'hmi', command: 'x', timing: { start: 'after', run: 'done' } }), ctx)).toMatch(/can't run until done/);
    expect(blockProblem(block('steps'), ctx)).toBe('Add a step, or load a scenario phase');
    expect(blockProblem(block('traffic', { flows: [{ id: 'f', client: 'hmi', server: 'hmi', protocol: 'tcp' }] }), ctx)).toBe('Flow 1 sends to itself');
    expect(blockProblem(block('command', { containerId: 'plc', command: 'id', attribution: { ports: 'tcp/99999' } }), ctx)).toMatch(/Ports like/);
  });

  it('parses ports', () => {
    expect(parsePorts('tcp/2404, 502 udp/53')).toEqual([
      { protocol: 'tcp', port: 2404 },
      { protocol: 'any', port: 502 },
      { protocol: 'udp', port: 53 },
    ]);
    expect(parsePorts('')).toEqual([]);
    expect(parsePorts('http')).toBeNull();
  });

  it('places a new block on the node above it', () => {
    const b = blockNear('command', scenarioB(), 3);
    expect(b).toMatchObject({ kind: 'command', containerId: 'attacker', label: 'none' });
    expect(blockNear('loop', scenarioB(), 0).containerId).toBe('');
  });

  it('maps the recipe to the recording request', () => {
    const req = toRecordingRequest(scenarioB());
    expect(req.points).toEqual([{ id: 'p1', target: { kind: 'link', connection_id: 'c1' }, filter: 'not port 22', snaplen: 128 }]);
    // Ids read as names in the dataset's label columns.
    expect(req.blocks!.map((b) => b.id)).toEqual(['b1-hmi-polling', 'b2-baseline', 'b3-scan', 'b4-open-breaker', 'b5-bulk']);
    expect(req.labeling!.rules!.map((r) => r.id)).toEqual(['r1-infrastructure', 'r2-infrastructure', 'r3-infrastructure']);
    const [poll, base, scan, write, bulk] = req.blocks!;
    expect(poll).toMatchObject({ kind: 'loop', node: 'hmi', command: 'poll plc', every_s: 2, label: 'benign', class_name: 'scada-poll', timing: { start: 'after', run: 'until_end', seconds: null } });
    expect(base).toMatchObject({ kind: 'wait', label: 'none', class_name: '', timing: { start: 'with', run: 'for', seconds: 60 } });
    expect(scan.attribution).toEqual({ origins: null, scope: 'initiated', targets: [], ports: [], flows: [] });
    expect(write.timing).toEqual({ start: 'after', offset_s: 5, run: 'done', seconds: null });
    expect(write.attribution!.flows).toEqual([{ from_node: 'historian', to_node: 'plc', protocol: 'tcp', port: 2404 }]);
    expect(bulk.flows).toEqual([{ generator: 'iperf3', id: 'f1', client: 'hmi', server: 'historian', protocol: 'udp', bitrate: '1M', parallel: 1, direction: 'forward', omit_s: 0 }]);
    expect(req.labeling!.rules!.map((r) => r.protocol)).toEqual(['ospf', 'igmp', 'icmp6']);
    expect(req.labeling!.rules![0]).toMatchObject({ label: 'benign', class_name: 'infrastructure', from_nodes: null, to_nodes: null });
    expect(req.outputs).toMatchObject({ flows: true, windows: true, counts: true, window_s: 1, formats: ['csv', 'parquet'] });
    expect(req).toMatchObject({ name: 'Scenario B', warmup_s: 3, tail_s: 3, duration_s: null, auto_build: true });
  });
});
