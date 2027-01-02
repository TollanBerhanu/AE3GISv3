import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, within } from '@testing-library/react';
import type { Registry } from '@/api/client';
import { applyCatalog } from '@/catalog/catalog';
import { CATALOG } from '@/test/catalogFixture';
import { TooltipProvider } from '@/ui';
import { RegistryHeader } from '../RegistryHeader';
import { registrySummary } from '../imagePolling';

vi.mock('../actions', () => ({ addRegistry: vi.fn(), removeRegistry: vi.fn(), syncRegistry: vi.fn() }));
const { removeRegistry } = await import('../actions');

const REG: Registry = {
  id: 'r1',
  namespace: 'lab',
  url: 'https://hub.docker.com/u/lab',
  hub_url: 'https://hub.docker.com/u/lab',
  created_at: '2026-10-07T10:00:00Z',
  synced_at: '2026-10-07T10:01:00Z',
  repositories: 6,
  skipped: 2,
  pending: ['later'],
  pulls_remaining: 10,
  loaded: [
    { ref: 'lab/edge-fw:latest', repo: 'edge-fw', tag: 'latest', type: 'firewall', name: 'Edge FW', platforms: ['linux/amd64'], new_type: false },
  ],
  rejected: [{ repo: 'broken', tag: 'latest', reasons: ['io.ae3gis.type is required: the node type this image is a variant of'] }],
  warnings: ['edge-fw: unknown label io.ae3gis.type.colour (ignored)'],
  active_job: null,
  last_job: null,
};

function renderHeader(reg: Registry = REG) {
  render(<TooltipProvider><RegistryHeader registry={reg} /></TooltipProvider>);
}

describe('RegistryHeader', () => {
  beforeEach(() => applyCatalog(CATALOG));

  it('summarises a sync, with its problems on one line', () => {
    expect(registrySummary(REG)).toBe('1 image loaded · 1 rejected · 1 pending');
    renderHeader();
    expect(screen.getByText('lab')).toBeInTheDocument();
    expect(screen.getByText(/2 of 6 repos not marked/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /1 rejected · 1 waiting for Docker Hub's pull limit · 1 warning/ })).toBeInTheDocument();
  });

  it('expands to rejection reasons, pending repos and warnings', () => {
    renderHeader();
    expect(screen.queryByText('broken:latest')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /1 rejected/ }));
    expect(screen.getByText('broken:latest')).toBeInTheDocument();
    expect(screen.getByText(/io.ae3gis.type is required/)).toBeInTheDocument();
    expect(screen.getByText(/10 Docker Hub pulls left/)).toBeInTheDocument();
    expect(screen.getByText(/unknown label io.ae3gis.type.colour/)).toBeInTheDocument();
  });

  it('shows no problem line for a clean sync', () => {
    renderHeader({ ...REG, rejected: [], pending: [], warnings: [] });
    expect(screen.queryByRole('button', { name: /rejected|warning|waiting/ })).not.toBeInTheDocument();
  });

  it('says what depends on a registry before removing it', async () => {
    const ids = { ref: 'lab/ids:latest', repo: 'ids', tag: 'latest', type: 'ids', name: 'IDS', platforms: ['linux/amd64'], new_type: true };
    renderHeader({ ...REG, loaded: [...REG.loaded!, ids] });
    const ask = async () => {
      fireEvent.keyDown(screen.getByRole('button', { name: 'More' }), { key: 'Enter' });
      fireEvent.click(await screen.findByRole('menuitem', { name: 'Remove registry…' }));
      return within(screen.getByRole('dialog', { name: 'Remove the registry lab?' }));
    };
    const dialog = await ask();
    expect(dialog.getByText(/2 images can no longer be picked.*Nodes of the type it added deploy as plain hosts/)).toBeInTheDocument();
    fireEvent.click(dialog.getByRole('button', { name: 'Cancel' }));
    expect(removeRegistry).not.toHaveBeenCalled();
    fireEvent.click((await ask()).getByRole('button', { name: 'Remove' }));
    expect(removeRegistry).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({ id: 'r1' }));
  });

  it('shows the running step while syncing', () => {
    const job = {
      id: 'j', kind: 'sync_registry', status: 'running', created_at: '2026-10-07T10:02:00Z',
      steps: [{ name: 'inspect', status: 'running', message: 'Reading edge-fw (1/2)', jobs: [] }],
    };
    renderHeader({ ...REG, active_job: job });
    expect(screen.getByText('Reading edge-fw (1/2)')).toBeInTheDocument();
  });
});
