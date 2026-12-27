import { act, renderHook, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { undo, useAppStore } from '@/store';

vi.mock('@/api/client', async (orig) => {
  const real = await orig<typeof import('@/api/client')>();
  return { ...real, setLinkConditions: vi.fn() };
});

import * as api from '@/api/client';
import { useLinkSync } from '../linkSync';

const S = () => useAppStore.getState();
const send = vi.mocked(api.setLinkConditions);
const WAN = { delayMs: 40 };

beforeEach(() => {
  send.mockReset();
  send.mockImplementation(async () => ({ version: S().version! + 1, job: null }));
  S().loadTopology({
    sites: [
      { id: 'a', name: 'A', location: '', position: { x: 0, y: 0 }, subnets: [], subnetConnections: [] },
      { id: 'b', name: 'B', location: '', position: { x: 300, y: 0 }, subnets: [], subnetConnections: [] },
    ],
    siteConnections: [{ id: 'c1', from: 'a', to: 'b' }],
  });
  S().setBackendInfo({ id: 'topo-1', name: 'Lab', status: 'deployed', version: 4 });
  renderHook(() => useLinkSync());
});

describe('link conditions on a running lab', () => {
  it('are sent as they change, undo included, and leave the editor clean', async () => {
    act(() => S().updateConnection('c1', { conditions: WAN }));
    await waitFor(() => expect(send).toHaveBeenLastCalledWith('topo-1', { c1: WAN }));
    await waitFor(() => expect(S().dirty).toBe(false));
    expect(S().version).toBe(5);
    act(() => undo());
    await waitFor(() => expect(send).toHaveBeenLastCalledWith('topo-1', { c1: null }));
    await waitFor(() => expect(S().dirty).toBe(false));
    expect(send).toHaveBeenCalledTimes(2);
  });

  it('do not save other edits', async () => {
    act(() => {
      S().updateSite('a', { name: 'Renamed' });
      S().updateConnection('c1', { conditions: WAN });
    });
    await waitFor(() => expect(S().version).toBe(5));
    expect(send).toHaveBeenCalledWith('topo-1', { c1: WAN });
    expect(S().dirty).toBe(true);
    expect(S().savedTopology?.sites[0].name).toBe('A');
    expect(S().savedTopology?.siteConnections[0].conditions).toEqual(WAN);
  });

  it('wait for a save when nothing is deployed', async () => {
    act(() => S().setDeployStatus('idle'));
    act(() => S().updateConnection('c1', { conditions: WAN }));
    await new Promise((r) => setTimeout(r, 300));
    expect(send).not.toHaveBeenCalled();
    expect(S().dirty).toBe(true);
  });

  it('keep our version when someone else saved in between, so that is noticed', async () => {
    send.mockResolvedValue({ version: 7, job: null });
    act(() => S().updateConnection('c1', { conditions: WAN }));
    await waitFor(() => expect(S().dirty).toBe(false));
    expect(S().version).toBe(4);
  });
});
