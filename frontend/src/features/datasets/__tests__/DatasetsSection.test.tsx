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
    for (const card of ['Capture groups', 'Activity', 'Labels']) expect(screen.getByRole('region', { name: card })).toBeInTheDocument();
  });

  it('adds a background row and a step by menu, labels them, and keeps Record off until it can record', async () => {
    const { hmi } = setup();
    const id = createRecipe();
    renderSection();
    const happens = screen.getByRole('region', { name: 'Activity' });
    fireEvent.keyDown(within(happens).getByRole('button', { name: /Add/ }), { key: 'Enter' });
    fireEvent.click(await screen.findByRole('menuitem', { name: /Periodic command/ }));
    fireEvent.click(within(happens).getByRole('button', { name: /Step/ }));
    expect(recipes()[0].background.map((b) => b.kind)).toEqual(['repeat']);
    expect(recipes()[0].steps.map((s) => s.kind)).toEqual(['command']);

    // Record waits: not saved, not deployed, nowhere to record, unfinished rows.
    const record = screen.getByRole('button', { name: 'Record' });
    expect(record).toBeDisabled();
    expect(screen.getByText('Topology not saved')).toBeInTheDocument();

    // The open step takes a new label, typed into its picker.
    fireEvent.click(within(happens).getAllByRole('combobox', { name: 'Label' }).at(-1)!);
    fireEvent.change(await screen.findByPlaceholderText(/Search or create label/), { target: { value: 'recon' } });
    fireEvent.click(await screen.findByRole('option', { name: /Create .recon./ }));
    expect(recipes()[0].steps[0].label).toBe('recon');
    expect(recipes()[0].labels.map((l) => l.name)).toEqual(['recon']);

    act(() => {
      S().editDatasetRecipe(id, (r) => {
        r.groups.push(newGroup('OT', { nodes: [hmi] }));
        Object.assign(r.background[0], { node: hmi, command: 'poll' });
        Object.assign(r.steps[0], { node: hmi, command: 'nmap -sn 10.0.3.0/24' });
      });
      useAppStore.setState({ backendId: 'topo1', deployStatus: 'deployed' });
    });
    expect(screen.getByText('Ready to record')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Record' }));
    expect(startRecording).toHaveBeenCalledWith('topo1', expect.objectContaining({ auto_build: true, recipe: expect.objectContaining({ id, labels: [{ name: 'recon', color: '' }] }) }));
  });

  it('asks how long to record when there are no steps', () => {
    const { hmi } = setup();
    const id = createRecipe();
    S().editDatasetRecipe(id, (r) => { r.groups.push(newGroup('OT', { nodes: [hmi] })); });
    useAppStore.setState({ backendId: 'topo1', deployStatus: 'deployed' });
    renderSection();
    expect(screen.getByRole('button', { name: 'Record' })).toBeDisabled();
    fireEvent.click(screen.getAllByRole('checkbox', { name: 'Fixed duration' })[0]);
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
    expect(within(groups).getByText(/2 devices · each device/)).toBeInTheDocument();
    fireEvent.click(within(groups).getByRole('radio', { name: 'Group edge' }));
    expect(recipes()[0].groups[0].listen).toBe('edge');
    fireEvent.click(within(groups).getByRole('radio', { name: 'Only' }));
    fireEvent.click(within(groups).getByRole('button', { name: 'TCP' }));
    fireEvent.click(within(groups).getByRole('button', { name: 'DNS' }));
    expect(recipes()[0].groups[0].filter).toMatchObject({ mode: 'only', protocols: ['tcp', 'dns'] });
    expect(within(groups).getByText(/TCP, DNS only/)).toBeInTheDocument();
    fireEvent.click(within(groups).getByRole('radio', { name: 'Headers only' }));
    expect(recipes()[0].groups[0].headers_only).toBe(true);
    // Excluding a member from its list.
    fireEvent.click(within(groups).getByRole('button', { name: '2 devices' }));
    fireEvent.click(within(groups).getByRole('button', { name: 'Exclude plc' }));
    expect(recipes()[0].groups[0].members).toMatchObject({ nodes: [hmi], exclude: [plc] });
    // Collapsing it clears the mark.
    fireEvent.click(within(groups).getByRole('button', { name: /^Group 1/, expanded: true }));
    expect(S().activeGroupId).toBeNull();
  });

  it('turns an older recipe\'s capture points into a group', () => {
    const { hmi } = setup();
    const id = createRecipe();
    S().editDatasetRecipe(id, (r) => { r.capture.push({ id: 'p1', target: { kind: 'node', node_id: hmi }, filter: 'tcp', headers_only: true }); });
    renderSection();
    const groups = screen.getByRole('region', { name: 'Capture groups' });
    expect(within(groups).getByText('Capture points')).toBeInTheDocument();
    expect(within(groups).getByText(/1 device · each device · custom · headers/)).toBeInTheDocument();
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
