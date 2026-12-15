import { describe, expect, it } from 'vitest';
import type { TopologyData } from '@/types/topology';
import {
  complete, defaultRecipe, ensureLabel, estimate, formatDuration, infrastructureRules, labelColor, labelOrder, labelUses,
  newBackground, newStep, planBlocks, recipeProblems, renameLabel, sshHosts, sshNodes, stepsFromPhase,
  type Recipe, type RecipeContext, type RecipeNode,
} from '../model';
import { devicesOf, linksOf, newGroup } from '../groups';

const nodes = new Map<string, RecipeNode>([
  ['hmi', { id: 'hmi', name: 'HMI', ip: '10.0.3.30/24' }],
  ['plc', { id: 'plc', name: 'PLC', ip: '10.0.3.50' }],
  ['kali', { id: 'kali', name: 'kali', ip: '10.0.9.5' }],
  ['hist', { id: 'hist', name: 'historian', ip: '10.0.4.10' }],
]);
const topology = {
  sites: [
    {
      id: 's',
      name: 'S',
      subnets: [
        {
          id: 'ot',
          name: 'OT',
          cidr: '10.0.3.0/24',
          containers: [...nodes.values()].map((n) => ({ id: n.id, name: n.name, type: 'workstation', ip: n.ip })),
          connections: [{ id: 'c1', from: 'hmi', to: 'plc' }],
        },
      ],
      subnetConnections: [],
    },
  ],
  siteConnections: [],
} as unknown as TopologyData;
const ctx: RecipeContext = { nodes, connections: new Set(['c1']), topology, devices: devicesOf(topology), links: linksOf(topology, null) };

function ready(): Recipe {
  const r = defaultRecipe('B');
  r.groups.push(newGroup('OT', { nodes: ['hmi'] }));
  r.background.push({ ...newBackground('repeat', 'hmi'), command: 'poll 10.0.3.50', label: 'scada-poll' });
  r.steps.push({ ...newStep('wait'), seconds: 20 });
  r.steps.push({ ...newStep('command', 'kali'), command: 'nmap -sn 10.0.3.0/24', label: 'recon' });
  return r;
}

describe('a recipe', () => {
  it('is complete and records once it says where, what and how long', () => {
    expect(recipeProblems(ready(), ctx)).toEqual([]);
    const empty = defaultRecipe('A');
    expect(recipeProblems(empty, ctx).map((p) => p.where)).toEqual(['capture', 'options']);
    empty.options.duration_s = 60;
    expect(recipeProblems(empty, ctx).map((p) => p.where)).toEqual(['capture']);
  });

  it('names what is unfinished, item by item', () => {
    const r = ready();
    r.steps[1].node = 'gone';
    r.background.push(newBackground('traffic'));
    r.rules.push({ ...infrastructureRules()[0], label: '' });
    r.options.formats = [];
    expect(recipeProblems(r, ctx).map((p) => p.text)).toEqual([
      'Background 2: No flows',
      'Step 2: Device not in the topology',
      'Rule without a label',
      'No output format',
    ]);
  });

  it('fills what a stored recipe lacks, keeping what it has', () => {
    const r = complete({ id: 'x', name: 'X', steps: [{ id: '', kind: 'wait', seconds: 5 } as never], options: { window_s: 2 } as never });
    expect(r.steps[0]).toMatchObject({ kind: 'wait', seconds: 5, label: '', also_from: [] });
    expect(r.steps[0].id).not.toBe('');
    expect(r.options).toMatchObject({ window_s: 2, warmup_s: 3, formats: ['csv', 'parquet'] });
    expect(r).toMatchObject({ id: 'x', default_label: 'unlabeled', labeled: true, groups: [], capture: [], rules: [] });
  });
});

describe('labels', () => {
  it('are the listed ones first, then those items use, in order', () => {
    const r = ready();
    r.labels.push({ name: 'exfil', color: '' });
    expect(labelOrder(r)).toEqual(['exfil', 'scada-poll', 'recon']);
    ensureLabel(r, 'recon');
    ensureLabel(r, 'unlabeled'); // the default label is never listed
    expect(r.labels.map((l) => l.name)).toEqual(['exfil', 'recon']);
  });

  it('are renamed everywhere and counted', () => {
    const r = ready();
    r.rules.push(...infrastructureRules());
    expect(labelUses(r, 'infrastructure')).toBe(3);
    renameLabel(r, 'recon', 'scan');
    expect(r.steps[1].label).toBe('scan');
    expect(labelUses(r, 'recon')).toBe(0);
  });

  it('take a chart colour by their place; the default label is muted', () => {
    const order = ['a', 'b'];
    expect(labelColor(order, 'b')).toBe('var(--chart-2)');
    expect(labelColor(order, 'unlabeled', 'unlabeled')).toBe('var(--fg-subtle)');
    expect(labelColor([...'abcdefg'], 'g')).toBe('var(--chart-1)');
  });
});

describe('ssh', () => {
  it('finds the hosts a command reaches, skipping option values', () => {
    expect(sshHosts("sshpass -p x ssh -o StrictHostKeyChecking=no -p 22 root@10.0.4.10 'c104 send'")).toEqual(['10.0.4.10']);
    expect(sshHosts('ssh historian uptime && /usr/bin/ssh -i k user@plc:22 ls')).toEqual(['historian', 'plc']);
    expect(sshHosts('echo ssh')).toEqual([]);
  });

  it('resolves them to devices by address or name', () => {
    expect(sshNodes('ssh root@10.0.3.30 ls; ssh Historian ls', nodes).map((n) => n.id)).toEqual(['hmi', 'hist']);
  });
});

describe('duration', () => {
  it('lays steps end to end; unfinished commands are a guess', () => {
    const { segments, total } = estimate(ready());
    expect(segments.map((s) => [s.start, s.end, s.estimated])).toEqual([[0, 20, false], [20, 25, true]]);
    expect(total).toBe(25);
    expect(formatDuration(125)).toBe('2m 5s');
  });

  it('plans a recording\'s blocks by stage: until-the-end blocks never hold the next back', () => {
    const { bars, total } = planBlocks([
      { id: 'bg', name: 'poll', kind: 'loop', timing: { start: 'after', run: 'until_end' } },
      { id: 'w', name: 'wait', kind: 'wait', timing: { start: 'after', run: 'for', seconds: 20 } },
      { id: 's', name: 'scan', kind: 'command', label: 'recon', timing: { start: 'after', run: 'done' } },
    ]);
    expect(bars.map((b) => [b.id, b.start, b.end, b.open])).toEqual([['bg', 0, 25, true], ['w', 0, 20, false], ['s', 20, 25, false]]);
    expect(total).toBe(25);
  });
});

it('turns a scenario phase into steps, quoting arguments', () => {
  const steps = stepsFromPhase({ executions: [{ containerId: 'kali', script: 'nmap', args: ['-sS', 'a b'] }] });
  expect(steps[0]).toMatchObject({ kind: 'command', node: 'kali', command: "nmap -sS 'a b'" });
});
