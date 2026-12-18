import { describe, expect, it } from 'vitest';
import type { TopologyData } from '@/types/topology';
import {
  activityBlocks, activityFromPhase, blockTitle, usesTarget, activityTimings, activityTotal, complete, defaultRecipe, emptyTargets, ensureLabel, formatDuration, groupMarks,
  infrastructureRules, itemTitle, labelColor, labelOrder, labelUses, moveLabel, newActivity, planBlocks, recipeProblems, removeLabel, renameLabel,
  sshHosts, sshNodes, type Activity, type Recipe, type RecipeContext, type RecipeNode,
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
  r.activity.push({ ...newActivity('command', 'hmi'), command: 'poll 10.0.3.50', repeat_s: 2, stop: 'end', label: 'scada-poll' });
  r.activity.push({ ...newActivity('wait'), seconds: 20 });
  r.activity.push({ ...newActivity('command', 'kali'), command: 'nmap -sn 10.0.3.0/24', label: 'recon' });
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
    r.activity[2].on.nodes = ['gone'];
    r.activity.push(newActivity('traffic'));
    r.activity.push({ ...newActivity('command', 'hmi'), command: 'curl {to}' }); // {to}: the older name of {target}
    r.activity.push({ ...newActivity('command', 'hmi'), command: 'x', stop: 'after', seconds: null });
    r.rules.push({ ...infrastructureRules()[0], label: '' });
    r.rules.push({ ...infrastructureRules()[0], a: { ...emptyTargets(), groups: ['ghost'] } });
    r.options.formats = [];
    expect(recipeProblems(r, ctx).map((p) => p.text)).toEqual([
      'Activity 3: Device removed',
      'Activity 4: No senders',
      'Activity 5: {target} needs targets',
      'Activity 6: No duration',
      'Rule without a label',
      'Rule: group removed',
      'No output format',
    ]);
  });

  it('needs something that ends, or a set duration', () => {
    const r = defaultRecipe('C');
    r.groups.push(newGroup('OT', { nodes: ['hmi'] }));
    r.activity.push({ ...newActivity('command', 'hmi'), command: 'poll', repeat_s: 5, stop: 'exit' }); // repeating never exits
    expect(recipeProblems(r, ctx).map((p) => p.text)).toEqual(['Nothing ends by itself: set how long to record']);
    r.activity.push({ ...newActivity('command', 'kali'), command: 'scan' });
    expect(recipeProblems(r, ctx)).toEqual([]);
  });

  it('fills what a stored recipe lacks, keeping what it has', () => {
    const r = complete({ id: 'x', name: 'X', activity: [{ id: '', kind: 'wait', seconds: 5 } as never], options: { window_s: 2 } as never });
    expect(r.activity[0]).toMatchObject({ kind: 'wait', seconds: 5, label: '', on: emptyTargets(), also: emptyTargets() });
    expect(r.activity[0].id).not.toBe('');
    expect(r.options).toMatchObject({ window_s: 2, warmup_s: 3, formats: ['csv', 'parquet'] });
    expect(r).toMatchObject({ id: 'x', default_label: 'unlabeled', labeled: true, groups: [], capture: [], background: [], steps: [], rules: [] });
  });

  it('reads an older recipe: background then steps as one timeline, rule node lists as sides', () => {
    const r = complete({
      id: 'old',
      name: 'Old',
      background: [
        { id: 'b1', kind: 'repeat', node: 'hmi', command: 'poll', every_s: 5, label: 'p' },
        { id: 'b2', kind: 'run', group: 'g', to_group: 'h', command: 'curl {to}' },
        { id: 'b3', kind: 'traffic', flows: [{ id: 'f', client: 'hmi', server: 'plc', protocol: 'udp', bitrate: '2M' }] },
      ] as never,
      steps: [
        { id: 's1', kind: 'wait', seconds: 10 },
        { id: 's2', kind: 'command', node: 'kali', command: 'scan', seconds: 30, also_from: ['hist'], label: 'r' },
      ] as never,
      rules: [{ id: 'r1', from_nodes: ['hmi'], to_nodes: null, protocol: 'any', port: null, label: 'x' }] as never,
    });
    expect(r.background).toEqual([]);
    expect(r.steps).toEqual([]);
    expect(r.activity.map((a) => [a.id, a.kind, a.start, a.stop, a.repeat_s])).toEqual([
      ['b1', 'command', 'after', 'end', 5],
      ['b2', 'command', 'with', 'end', null],
      ['b3', 'traffic', 'with', 'end', null],
      ['s1', 'wait', 'after', 'after', null],
      ['s2', 'command', 'after', 'after', null],
    ]);
    expect(r.activity[1]).toMatchObject({ on: { groups: ['g'] }, to: { groups: ['h'] } });
    expect(r.activity[2]).toMatchObject({ on: { nodes: ['hmi'] }, to: { nodes: ['plc'] }, protocol: 'udp', bitrate: '2M' });
    expect(r.activity[4]).toMatchObject({ on: { nodes: ['kali'] }, seconds: 30, also: { nodes: ['hist'] }, label: 'r' });
    expect(r.rules[0]).toMatchObject({ a: { nodes: ['hmi'] }, b: emptyTargets(), from_nodes: null });
  });

  it('gives a group stored without an id the same id on every read (the canvas and the panel agree)', () => {
    const stored = { id: 'r', name: 'R', groups: [{ name: 'OT', members: { nodes: ['hmi'] } }] } as never;
    expect(complete(stored).groups[0].id).toBe('g1');
    expect(complete(stored).groups[0].id).toBe('g1');
    const t = { ...topology, datasets: [stored] } as TopologyData;
    const marks = groupMarks(t, 'r', 'g1');
    expect([...marks!.nodes.keys()]).toEqual(['hmi']);
    expect([...marks!.links.keys()]).toEqual(['c1']);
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
    expect(r.activity[2].label).toBe('scan');
    expect(labelUses(r, 'recon')).toBe(0);
  });

  it('move by priority and go away everywhere', () => {
    const r = ready();
    expect(labelOrder(r)).toEqual(['scada-poll', 'recon']);
    moveLabel(r, 1, -1);
    expect(labelOrder(r)).toEqual(['recon', 'scada-poll']);
    removeLabel(r, 'recon');
    expect(labelOrder(r)).toEqual(['scada-poll']);
    expect(r.activity[2].label).toBe('');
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

describe('the timeline', () => {
  it('mirrors the backend: items after or with the previous, stopping by exit, time or the end', () => {
    const r = ready();
    r.activity.push({ ...newActivity('command', 'hmi'), command: 'x', start: 'with', stop: 'after', seconds: 7 });
    const blocks = activityBlocks(r);
    expect(blocks.map((b) => [b.timing?.start, b.timing?.run, b.timing?.seconds])).toEqual([
      ['after', 'until_end', null],
      ['after', 'for', 20],
      ['after', 'done', null],
      ['with', 'for', 7],
    ]);
    const { bars, total } = planBlocks(blocks);
    expect(bars.map((b) => [b.start, b.end])).toEqual([[0, 27], [0, 20], [20, 25], [20, 27]]);
    expect(total).toBe(27);
    expect(activityTotal(r)).toBe(27);
    r.options.duration_s = 600;
    expect(activityTotal(r)).toBe(600);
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

it('turns a scenario phase into commands, quoting arguments', () => {
  const items = activityFromPhase({ executions: [{ containerId: 'kali', script: 'nmap', args: ['-sS', 'a b'] }] });
  expect(items[0]).toMatchObject({ kind: 'command', on: { nodes: ['kali'] }, command: "nmap -sS 'a b'" });
});

describe('items in words', () => {
  const at = (over: Partial<Activity>): Activity => ({ ...newActivity('command'), ...over });
  const wait = (seconds: number): Activity => ({ ...newActivity('wait'), seconds });

  it('says when each item runs, as the timeline stages them', () => {
    const items = [
      at({ command: 'curl', repeat_s: 2, stop: 'end' }),
      at({ command: 'ping', start: 'with', repeat_s: 10, stop: 'end' }),
      wait(30), // after two items that run until the end: from the start
      at({ command: 'nmap' }),
      at({ command: 'nping', stop: 'after', seconds: 30 }),
      at({ command: 'tcpdump', start: 'with', stop: 'end' }),
      at({ command: 'echo' }),
    ];
    expect(activityTimings(items)).toEqual([
      'from the start · every 2s · until the recording ends',
      'with #1 · every 10s · until the recording ends',
      'from the start · for 30s',
      'after #3 · until it exits',
      'after #4 · stops after 30s',
      'with #5 · until the recording ends',
      'after #5 · until it exits',
    ]);
  });

  it('names several items held back on', () => {
    const items = [at({ command: 'a' }), at({ command: 'b', start: 'with' }), at({ command: 'c' })];
    expect(activityTimings(items)[2]).toBe('after #1–#2 · until it exits');
  });

  it('titles an item by who runs which program', () => {
    const describe = (t: { nodes: string[] }) => t.nodes.join(', ') || '?';
    expect(itemTitle(at({ on: { nodes: ['attacker'], groups: [], subnets: [] }, command: 'sudo nmap -T4 {target}' }), describe)).toBe('attacker · nmap');
    expect(itemTitle(at({ on: { nodes: ['ws-1'], groups: [], subnets: [] }, command: 'FOO=1 /usr/bin/curl -s x' }), describe)).toBe('ws-1 · curl');
    expect(itemTitle(wait(90), describe)).toBe('Wait 1m 30s');
    expect(itemTitle({ ...newActivity('traffic'), on: { nodes: ['a'], groups: [], subnets: [] }, to: { nodes: ['b'], groups: [], subnets: [] } }, describe)).toBe('a → b');
    expect(itemTitle(at({ command: '' }), describe)).toBe('? · …');
  });
});

describe('recorded blocks in the panel\'s words', () => {
  it('names a block by where and what, else keeps the backend\'s name', () => {
    expect(blockTitle({ id: 'a1', name: 'Every 1 s on Clients: curl …', kind: 'group', who: 'Clients', shown: 'curl -s http://{target}/' }, 0)).toBe('1. Clients · curl');
    expect(blockTitle({ id: 'a2', name: 'Traffic A → B', kind: 'traffic', who: 'A → B', shown: 'TCP 1M' }, 1)).toBe('2. A → B');
    expect(blockTitle({ id: 'a3', name: 'Wait 20 s', kind: 'wait', timing: { run: 'for', seconds: 20 } }, 2)).toBe('3. Wait 20s');
    expect(blockTitle({ id: 'a4', name: 'Every 5 s on hmi: poll', kind: 'loop' }, 3)).toBe('4. Every 5 s on hmi: poll');
  });
});

describe('the target placeholder', () => {
  it('is {target}, and {to} still counts', () => {
    expect(usesTarget('curl http://{target}/')).toBe(true);
    expect(usesTarget('nmap {to}')).toBe(true);
    expect(usesTarget('ping -c1 10.0.0.1')).toBe(false);
  });
});

