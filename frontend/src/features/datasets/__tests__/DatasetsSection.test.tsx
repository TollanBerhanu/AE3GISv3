import { beforeEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { clearHistory, useAppStore } from '@/store';
import { applyCatalog } from '@/catalog/catalog';
import { TooltipProvider } from '@/ui';
import { CATALOG } from '@/test/catalogFixture';
import type { TopologyData } from '@/types/topology';
import { DatasetsSection } from '../DatasetsSection';
import { createRecipe } from '../actions';
import { newGroup } from '../groups';

// No backend here: the panel's live lab view and its recordings list are seams.
vi.mock('@/features/pulse/useLabPulse', () => ({ useLabPulse: () => {} }));
const startRecording = vi.fn();
vi.mock('@/api/client', async (orig) => ({
  ...(await orig<typeof import('@/api/client')>()),
  listRecordings: vi.fn(async () => []),
  startRecording: (...args: unknown[]) => startRecording(...args),
}));

const S = () => useAppStore.getState();
const recipes = () => (S().topology as TopologyData).datasets ?? [];

function setup() {
  const siteId = S().addSite({ name: 'S' });
  const sn = S().addSubnet({ siteId, name: 'OT', cidr: '10.0.3.0/24', autoInfra: false })!;
  const hmi = S().addContainer({ subnetId: sn, type: 'workstation', name: 'hmi', ip: '10.0.3.30' })!;
  const plc = S().addContainer({ subnetId: sn, type: 'workstation', name: 'plc', ip: '10.0.3.50' })!;
  S().addConnection({ from: hmi, to: plc });
  S().markClean();
  return { hmi, plc };
}

beforeEach(() => {
  applyCatalog(CATALOG);
  useAppStore.setState({ catalog: CATALOG, catalogStatus: 'ready', dockTabs: [], activeDockTabId: null, activity: [], deployStatus: 'idle', backendId: null });
  S().newTopology('Test');
  S().resetDatasetSession();
  clearHistory();
  startRecording.mockReset();
});

const renderSection = () => render(<TooltipProvider><DatasetsSection onSave={vi.fn()} /></TooltipProvider>);

describe('DatasetsSection', () => {
  it('explains itself when empty, and makes a recipe', () => {
    setup();
    renderSection();
    expect(screen.getByText('No datasets')).toBeInTheDocument();
    fireEvent.click(screen.getAllByRole('button', { name: /New dataset/ })[0]);
    expect(recipes()).toHaveLength(1);
    expect(screen.getByRole('tab', { name: 'Dataset 1' })).toHaveAttribute('aria-selected', 'true');
    for (const card of ['Capture groups', 'Activity', 'Labeling']) expect(screen.getByRole('region', { name: card })).toBeInTheDocument();
  });

  it('adds timeline items by menu, repeats and stops them, labels them, and keeps Record off until it can record', async () => {
    const { hmi } = setup();
    const id = createRecipe();
    renderSection();
    const happens = screen.getByRole('region', { name: 'Activity' });
    const addItem = async (name: RegExp) => {
      fireEvent.keyDown(within(happens).getByRole('button', { name: /^Add$/ }), { key: 'Enter' });
      fireEvent.click(await screen.findByRole('menuitem', { name }));
    };
    await addItem(/Command/);
    expect(recipes()[0].activity.map((a) => [a.kind, a.stop])).toEqual([['command', 'exit']]);

    // Repeating: it never exits by itself, so it stops at the end.
    fireEvent.click(within(happens).getByRole('switch', { name: 'Repeat' }));
    expect(recipes()[0].activity[0]).toMatchObject({ repeat_s: 30, stop: 'end' });
    const stop = within(happens).getByRole('radiogroup', { name: 'Stop' });
    expect(within(stop).getByRole('radio', { name: 'When it exits' })).toBeDisabled();
    fireEvent.click(within(stop).getByRole('radio', { name: 'After' }));
    expect(recipes()[0].activity[0]).toMatchObject({ stop: 'after', seconds: 60 });

    // Record waits: not saved, not deployed, nowhere to record, unfinished rows.
    const record = screen.getByRole('button', { name: 'Record' });
    expect(record).toBeDisabled();
    expect(screen.getByText('Topology not saved')).toBeInTheDocument();

    // The open item takes a new label, typed into its picker.
    fireEvent.click(within(happens).getByRole('combobox', { name: 'Label' }));
    fireEvent.change(await screen.findByPlaceholderText(/Search or create label/), { target: { value: 'recon' } });
    fireEvent.click(await screen.findByRole('option', { name: /Create .recon./ }));
    expect(recipes()[0].activity[0].label).toBe('recon');
    expect(recipes()[0].labels.map((l) => l.name)).toEqual(['recon']);

    await addItem(/Wait/);
    expect(recipes()[0].activity.map((a) => a.kind)).toEqual(['command', 'wait']);

    act(() => {
      S().editDatasetRecipe(id, (r) => {
        r.groups.push(newGroup('OT', { nodes: [hmi] }));
        Object.assign(r.activity[0], { on: { nodes: [hmi], groups: [], subnets: [] }, command: 'poll' });
      });
      useAppStore.setState({ backendId: 'topo1', deployStatus: 'deployed' });
    });
    expect(screen.getByText('Ready to record')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Record' }));
    expect(startRecording).toHaveBeenCalledWith('topo1', expect.objectContaining({ auto_build: true, recipe: expect.objectContaining({ id, labels: [{ name: 'recon', color: '' }] }) }));
  });

  it('runs a command on a group, with {to} targets picked by search', async () => {
    const { hmi, plc } = setup();
    const id = createRecipe();
    S().editDatasetRecipe(id, (r) => { r.groups.push({ ...newGroup('Hosts', { nodes: [hmi, plc] }), id: 'hosts' }); });
    renderSection();
    const happens = screen.getByRole('region', { name: 'Activity' });
    fireEvent.keyDown(within(happens).getByRole('button', { name: /^Add$/ }), { key: 'Enter' });
    fireEvent.click(await screen.findByRole('menuitem', { name: /Command/ }));
    fireEvent.click(within(happens).getByRole('button', { name: 'Add: Run on' }));
    fireEvent.click(await screen.findByRole('option', { name: /Hosts/ }));
    expect(recipes()[0].activity[0].on.groups).toEqual(['hosts']);
    fireEvent.keyDown(document.activeElement!, { key: 'Escape' });
    // Targets appear once the command uses {to}.
    expect(within(happens).queryByRole('group', { name: 'Targets' })).toBeNull();
    act(() => { S().editDatasetRecipe(id, (r) => { r.activity[0].command = 'ping -c1 {to}'; }); });
    fireEvent.click(within(happens).getByRole('button', { name: 'Add: Targets' }));
    fireEvent.change(await screen.findByPlaceholderText(/Search groups, subnets, devices/), { target: { value: 'plc' } });
    fireEvent.click(await screen.findByRole('option', { name: /plc/ }));
    expect(recipes()[0].activity[0].to.nodes).toEqual([plc]);
  });

  it('asks how long to record when nothing ends by itself', () => {
    const { hmi } = setup();
    const id = createRecipe();
    S().editDatasetRecipe(id, (r) => { r.groups.push(newGroup('OT', { nodes: [hmi] })); });
    useAppStore.setState({ backendId: 'topo1', deployStatus: 'deployed' });
    renderSection();
    expect(screen.getByRole('button', { name: 'Record' })).toBeDisabled();
    fireEvent.click(within(screen.getByRole('radiogroup', { name: 'Recording ends' })).getByRole('radio', { name: 'After' }));
    expect(recipes()[0].options.duration_s).toBe(300);
    expect(screen.getByRole('button', { name: 'Record' })).toBeEnabled();
  });

  it('makes a group from the canvas selection, marks its members, and edits where and what it captures', async () => {
    const { hmi, plc } = setup();
    createRecipe();
    act(() => { S().selectNodes([hmi, plc]); });
    renderSection();
    const groups = screen.getByRole('region', { name: 'Capture groups' });
    fireEvent.click(within(groups).getByRole('button', { name: /Group/ }));
    const [g] = recipes()[0].groups;
    expect(g.members.nodes).toEqual([hmi, plc]);
    // It opens: the canvas marks its members.
    expect(S().activeGroupId).toBe(g.id);
    expect(within(groups).getByRole('button', { name: /^Group 1\s*2 devices/, expanded: true })).toBeInTheDocument();
    fireEvent.click(within(groups).getByRole('radio', { name: 'Group boundary' }));
    expect(recipes()[0].groups[0].listen).toBe('edge');

    // Protocols and ports from one search.
    fireEvent.click(within(groups).getByRole('radio', { name: 'Only' }));
    fireEvent.click(within(groups).getByRole('button', { name: 'Protocol or port: Protocols and ports' }));
    fireEvent.click(await screen.findByRole('option', { name: /^TCP/ }));
    fireEvent.change(screen.getByPlaceholderText(/Protocol, or a port/), { target: { value: '8443' } });
    fireEvent.click(await screen.findByRole('option', { name: /Port 8443/ }));
    expect(recipes()[0].groups[0].filter).toMatchObject({ mode: 'only', protocols: ['tcp'], ports: ['8443'] });
    fireEvent.keyDown(document.activeElement!, { key: 'Escape' });
    expect(within(groups).getByText(/TCP, port 8443 only/)).toBeInTheDocument();

    // The rest is folded away, and folds back.
    expect(within(groups).queryByRole('radio', { name: 'Headers only' })).toBeNull();
    fireEvent.click(within(groups).getByRole('button', { name: /More options/ }));
    fireEvent.click(within(groups).getByRole('radio', { name: 'Headers only' }));
    expect(recipes()[0].groups[0].headers_only).toBe(true);
    expect(within(groups).getByRole('button', { name: /More options\s*· 1 set/ })).toHaveAttribute('aria-expanded', 'true');
    fireEvent.click(within(groups).getByRole('button', { name: /More options/ }));
    expect(within(groups).queryByRole('radio', { name: 'Headers only' })).toBeNull();

    // Excluding a member from its list.
    fireEvent.click(within(groups).getByRole('button', { name: '2 devices' }));
    fireEvent.click(within(groups).getByRole('button', { name: 'Exclude plc' }));
    expect(recipes()[0].groups[0].members).toMatchObject({ nodes: [hmi], exclude: [plc] });
    // Collapsing it clears the mark; resting the pointer on it previews it.
    fireEvent.click(within(groups).getByRole('button', { name: /^Group 1/, expanded: true }));
    expect(S().activeGroupId).toBeNull();
    fireEvent.mouseEnter(within(groups).getByRole('button', { name: /^Group 1/ }).closest('li')!);
    expect(S().previewGroupId).toBe(g.id);
  });

  it('reads an older recipe: capture points as a group, background and steps as a timeline', () => {
    const { hmi } = setup();
    const id = createRecipe();
    S().editDatasetRecipe(id, (r) => {
      r.capture.push({ id: 'p1', target: { kind: 'node', node_id: hmi }, filter: 'tcp', headers_only: true });
      r.background.push({ id: 'b1', kind: 'repeat', node: hmi, group: '', to_group: '', command: 'poll', every_s: 5, flows: [], protocol: 'tcp', bitrate: '1M', label: '' });
      r.steps.push({ id: 's1', kind: 'wait', node: '', command: '', seconds: 10, label: '', also_from: [] });
    });
    renderSection();
    const groups = screen.getByRole('region', { name: 'Capture groups' });
    expect(within(groups).getByText('Capture points')).toBeInTheDocument();
    expect(within(groups).getByText(/1 device · custom · headers/)).toBeInTheDocument();
    const happens = screen.getByRole('region', { name: 'Activity' });
    expect(within(happens).getAllByText('$ poll').length).toBeGreaterThan(0);
    expect(within(happens).getAllByText('Wait 10s').length).toBeGreaterThan(0);
  });

  it('refuses to record while something else drives the lab', () => {
    const { hmi } = setup();
    const id = createRecipe();
    S().editDatasetRecipe(id, (r) => {
      r.groups.push(newGroup('OT', { nodes: [hmi] }));
      r.options.duration_s = 30;
    });
    useAppStore.setState({
      backendId: 'topo1',
      deployStatus: 'deployed',
      activity: [{ job_id: 'j1', kind: 'traffic', status: 'running', label: 'noise', node_ids: [], connection_ids: [], started_at: null, message: null }],
    });
    renderSection();
    expect(screen.getByRole('button', { name: 'Record' })).toBeDisabled();
    expect(screen.getByText(/Traffic run running/)).toBeInTheDocument();
  });
});
