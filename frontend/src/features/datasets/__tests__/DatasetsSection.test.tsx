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
    expect(screen.getByRole('region', { name: 'Capture points' })).toBeInTheDocument();
  });

  it('builds a recipe in place and keeps Record off until it can record', async () => {
    const { hmi } = setup();
    const id = createRecipe();
    renderSection();
    const activity = screen.getByRole('region', { name: 'Activity' });
    fireEvent.keyDown(within(activity).getByRole('button', { name: /Add block/ }), { key: 'Enter' });
    fireEvent.click(await screen.findByRole('menuitem', { name: /Loop/ }));
    expect(recipes()[0].blocks.map((b) => b.kind)).toEqual(['loop']);
    // Record waits: not saved, not deployed, no capture point, an unfinished block.
    const record = screen.getByRole('button', { name: 'Record' });
    expect(record).toBeDisabled();
    expect(screen.getByText('Save the topology')).toBeInTheDocument();
    act(() => {
      S().editDatasetRecipe(id, (r) => {
        r.points.push({ id: 'p1', target: { kind: 'node', node_id: hmi } });
        Object.assign(r.blocks[0], { containerId: hmi, command: 'poll', label: 'benign', className: 'poll' });
        r.durationS = 60;
      });
      useAppStore.setState({ backendId: 'topo1', deployStatus: 'deployed' });
    });
    expect(screen.getByText('Ready to record')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Record' })).toBeEnabled();
    // The timeline shows the block, labelled.
    expect(screen.getAllByText('Loop').length).toBeGreaterThan(0);
  });

  it('refuses to record while something else drives the lab', () => {
    const { hmi } = setup();
    const id = createRecipe();
    S().editDatasetRecipe(id, (r) => {
      r.points.push({ id: 'p1', target: { kind: 'node', node_id: hmi } });
      r.durationS = 30;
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
