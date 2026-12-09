import { beforeEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { clearHistory, useAppStore } from '@/store';
import { applyCatalog } from '@/catalog/catalog';
import { TooltipProvider } from '@/ui';
import { CATALOG } from '@/test/catalogFixture';
import type { TopologyData } from '@/types/topology';
import { DatasetsSection } from '../DatasetsSection';
import { createRecipe } from '../actions';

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
    expect(screen.getByText('Record a labelled dataset')).toBeInTheDocument();
    fireEvent.click(screen.getAllByRole('button', { name: /New dataset/ })[0]);
    expect(recipes()).toHaveLength(1);
    expect(screen.getByRole('tab', { name: 'Dataset 1' })).toHaveAttribute('aria-selected', 'true');
    for (const card of ['Record at', 'What happens', 'Labels']) expect(screen.getByRole('region', { name: card })).toBeInTheDocument();
  });

  it('adds a background row and a step by menu, labels them, and keeps Record off until it can record', async () => {
    const { hmi } = setup();
    const id = createRecipe();
    renderSection();
    const happens = screen.getByRole('region', { name: 'What happens' });
    fireEvent.keyDown(within(happens).getByRole('button', { name: /Add/ }), { key: 'Enter' });
    fireEvent.click(await screen.findByRole('menuitem', { name: /Repeat a command/ }));
    fireEvent.click(within(happens).getByRole('button', { name: /Step/ }));
    expect(recipes()[0].background.map((b) => b.kind)).toEqual(['repeat']);
    expect(recipes()[0].steps.map((s) => s.kind)).toEqual(['command']);

    // Record waits: not saved, not deployed, nowhere to record, unfinished rows.
    const record = screen.getByRole('button', { name: 'Record' });
    expect(record).toBeDisabled();
    expect(screen.getByText('Save the topology')).toBeInTheDocument();

    // The open step takes a new label, typed into its picker.
    fireEvent.click(within(happens).getAllByRole('combobox', { name: 'Label' }).at(-1)!);
    fireEvent.change(await screen.findByPlaceholderText(/Find or type a new label/), { target: { value: 'recon' } });
    fireEvent.click(await screen.findByRole('option', { name: /Create .recon./ }));
    expect(recipes()[0].steps[0].label).toBe('recon');
    expect(recipes()[0].labels.map((l) => l.name)).toEqual(['recon']);

    act(() => {
      S().editDatasetRecipe(id, (r) => {
        r.capture.push({ id: 'p1', target: { kind: 'node', node_id: hmi }, filter: '', headers_only: false });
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
    S().editDatasetRecipe(id, (r) => { r.capture.push({ id: 'p1', target: { kind: 'node', node_id: hmi }, filter: '', headers_only: false }); });
    useAppStore.setState({ backendId: 'topo1', deployStatus: 'deployed' });
    renderSection();
    expect(screen.getByRole('button', { name: 'Record' })).toBeDisabled();
    fireEvent.click(screen.getAllByRole('checkbox', { name: 'Record for a set time' })[0]);
    expect(recipes()[0].options.duration_s).toBe(300);
    expect(screen.getByRole('button', { name: 'Record' })).toBeEnabled();
  });

  it('refuses to record while something else drives the lab', () => {
    const { hmi } = setup();
    const id = createRecipe();
    S().editDatasetRecipe(id, (r) => {
      r.capture.push({ id: 'p1', target: { kind: 'node', node_id: hmi }, filter: '', headers_only: false });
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
