import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { undo, useAppStore } from '@/store';
import { TooltipProvider } from '@/ui';

vi.mock('@/api/client', async (orig) => {
  const real = await orig<typeof import('@/api/client')>();
  return {
    ...real,
    listCheckpoints: vi.fn(), saveCheckpoint: vi.fn(), restoreCheckpoint: vi.fn(), deleteCheckpoint: vi.fn(),
    updateTopology: vi.fn(), getTopology: vi.fn(), getRuntime: vi.fn(), getJob: vi.fn(),
  };
});

import * as api from '@/api/client';
import { CheckpointsButton } from '../CheckpointsButton';
import { startPolling, stopPolling } from '../statusPolling';

const S = () => useAppStore.getState();
const CLEAN = { id: 'c1', name: 'Clean install', created_at: '2026-12-25T10:00:00Z', nodes: 3, same_lab: false };
const site = (id: string, name: string) => ({ id, name, location: '', position: { x: 0, y: 0 }, subnets: [], subnetConnections: [] });
const job = (kind: string, status = 'queued', extra = {}) => ({ id: `j-${kind}`, kind, status, steps: [], params: { name: 'Clean install' }, ...extra }) as unknown as api.Job;
const record = (version: number, name = 'A') => ({
  id: 't1', name: 'demo', status: 'deployed', version, data: { sites: [site('a', name)], siteConnections: [] },
}) as unknown as api.TopologyRecord;
const runtime = (over: Partial<api.Runtime>) => vi.mocked(api.getRuntime).mockResolvedValue({
  topology_id: 't1', status: 'deployed', version: 1, active_job: null, activity: [], nodes: [], saved: null, deployed_at: null, ...over,
} as api.Runtime);

function show() {
  render(<TooltipProvider><CheckpointsButton /></TooltipProvider>);
}
async function openList() {
  show();
  fireEvent.click(await screen.findByRole('button', { name: 'Checkpoints' }));
}

beforeEach(() => {
  vi.clearAllMocks();
  S().clearBackend();
  S().setCheckpointsOpen(false);
  S().loadTopology({ sites: [site('a', 'A')], siteConnections: [] });
  S().setBackendInfo({ id: 't1', name: 'demo', status: 'deployed', version: 1 });
  vi.mocked(api.listCheckpoints).mockResolvedValue([CLEAN]);
  vi.mocked(api.saveCheckpoint).mockResolvedValue(job('checkpoint'));
  vi.mocked(api.restoreCheckpoint).mockResolvedValue(job('restore'));
  vi.mocked(api.updateTopology).mockResolvedValue(record(2));
  runtime({});
});
afterEach(() => stopPolling());

describe('checkpoints', () => {
  it('are out of sight until there is something to save or go back to', async () => {
    S().setDeployStatus('idle');
    vi.mocked(api.listCheckpoints).mockResolvedValue([]);
    show();
    await waitFor(() => expect(api.listCheckpoints).toHaveBeenCalled());
    expect(screen.queryByRole('button', { name: 'Checkpoints' })).toBeNull();
  });

  it('saves the canvas, then the lab, under the name typed', async () => {
    S().updateSite('a', { name: 'B' });
    await openList();
    fireEvent.change(screen.getByLabelText('Checkpoint name'), { target: { value: ' Before the attack ' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(api.saveCheckpoint).toHaveBeenCalledWith('t1', 'Before the attack'));
    expect(api.updateTopology).toHaveBeenCalled();
    expect(S().deployStatus).toBe('deployed');
  });

  it('names an unnamed one', async () => {
    await openList();
    await screen.findByText('Clean install');
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(api.saveCheckpoint).toHaveBeenCalledWith('t1', 'Checkpoint 2'));
  });

  it('asks before going back, and closing the question changes nothing', async () => {
    await openList();
    fireEvent.click(await screen.findByRole('button', { name: 'Go back' }));
    fireEvent.click(screen.getByRole('button', { name: 'Close' }));
    expect(api.restoreCheckpoint).not.toHaveBeenCalled();
  });

  it('with the lab off, asks only about what would be lost', async () => {
    S().setDeployStatus('idle');
    runtime({ status: 'deploying' });
    vi.mocked(api.listCheckpoints).mockResolvedValue([{ ...CLEAN, same_lab: true }]);
    await openList();
    const goBack = async () => fireEvent.click(await screen.findByRole('button', { name: 'Go back' }));
    const reopen = () => fireEvent.click(screen.getByRole('button', { name: 'Checkpoints' }));

    // The lab saved when it was stopped goes; nothing runs that could stop.
    act(() => S().setSavedState({ created_at: '2026-12-25T10:00:00Z', nodes: 3 }));
    await goBack();
    expect(screen.getByRole('dialog')).toHaveTextContent('the lab you saved when you stopped it');
    expect(screen.getByRole('dialog')).not.toHaveTextContent('programs');
    fireEvent.click(screen.getByRole('button', { name: 'Close' }));
    act(() => S().setSavedState(null));

    // So do devices drawn since.
    act(() => S().updateSite('a', { name: 'B' }));
    reopen();
    await goBack();
    expect(screen.getByRole('dialog')).toHaveTextContent('replaces the current devices.');
    fireEvent.click(screen.getByRole('button', { name: 'Close' }));
    act(() => undo());
    expect(api.restoreCheckpoint).not.toHaveBeenCalled();

    reopen();
    await goBack();
    await waitFor(() => expect(api.restoreCheckpoint).toHaveBeenCalledWith('t1', 'c1', { save: false }));
    expect(screen.queryByText('Save before going back?')).toBeNull();
  });

  it('saves unsaved edits into the checkpoint made before going back', async () => {
    runtime({ status: 'destroying' });
    S().updateSite('a', { name: 'B' });
    await openList();
    fireEvent.click(await screen.findByRole('button', { name: 'Go back' }));
    fireEvent.click(screen.getByRole('button', { name: /Save & go back/ }));
    await waitFor(() => expect(api.restoreCheckpoint).toHaveBeenCalledWith('t1', 'c1', { save: true }));
    expect(api.updateTopology).toHaveBeenCalled();
    await waitFor(() => expect(S().deployStatus).toBe('destroying'));
  });

  it('going back replaces unsaved edits, and undo has them', async () => {
    S().updateSite('a', { name: 'Unsaved' });
    runtime({ status: 'deploying', version: 2, active_job: job('restore', 'running') });
    vi.mocked(api.getTopology).mockResolvedValue(record(2, 'Restored'));
    startPolling('t1');
    await waitFor(() => expect(S().topology.sites[0].name).toBe('Restored'));
    expect(S().dirty).toBe(false);
    undo();
    expect(S().topology.sites[0].name).toBe('Unsaved');
    expect(S().dirty).toBe(true);
  });

  it('going back replaces unsaved edits also when the saved design was the checkpoint\'s', async () => {
    S().updateSite('a', { name: 'Unsaved' });
    vi.mocked(api.getTopology).mockResolvedValue(record(1, 'A'));
    vi.mocked(api.getJob).mockResolvedValue(job('restore', 'succeeded'));
    runtime({ status: 'destroying', active_job: job('restore', 'running') });
    await openList();
    fireEvent.click(await screen.findByRole('button', { name: 'Go back' }));
    fireEvent.click(screen.getByRole('button', { name: /Don.t save/ }));
    await waitFor(() => expect(S().deployStatus).toBe('destroying'));
    expect(S().topology.sites[0].name).toBe('Unsaved');
    runtime({});
    await waitFor(() => expect(S().topology.sites[0].name).toBe('A'), { timeout: 4000 });
    expect(S().dirty).toBe(false);
  });

  it('deletes only after a second click', async () => {
    vi.mocked(api.deleteCheckpoint).mockResolvedValue(undefined);
    await openList();
    fireEvent.click(await screen.findByRole('button', { name: 'Delete Clean install' }));
    expect(api.deleteCheckpoint).not.toHaveBeenCalled();
    vi.mocked(api.listCheckpoints).mockResolvedValue([]);
    fireEvent.click(screen.getByRole('button', { name: 'Delete' }));
    await waitFor(() => expect(api.deleteCheckpoint).toHaveBeenCalledWith('t1', 'c1'));
    await waitFor(() => expect(screen.queryByText('Clean install')).toBeNull());
  });
});
