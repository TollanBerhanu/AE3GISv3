import { beforeEach, describe, expect, it, vi } from 'vitest';
import { useAppStore } from '@/store';

vi.mock('@/api/client', async (orig) => ({ ...(await orig<typeof import('@/api/client')>()), getOpenTerminals: vi.fn() }));
vi.mock('../sessions', () => ({ acquireSession: vi.fn() }));

import * as api from '@/api/client';
import { restoreTerminals } from '../restore';
import { acquireSession } from '../sessions';

const S = () => useAppStore.getState();
const open = (...nodes: [string, boolean][]) => vi.mocked(api.getOpenTerminals).mockResolvedValue(nodes.map(([node_id, shown]) => ({ node_id, shown })));
const tabs = () => S().dockTabs.map((t) => t.id);

beforeEach(() => {
  vi.clearAllMocks();
  sessionStorage.clear();
  S().closeAllDockTabs();
  const containers = ['h1', 'h2', 'h3'].map((id) => ({ id, name: id.toUpperCase(), ip: '', type: 'pc', position: { x: 0, y: 0 } }));
  S().loadTopology({
    sites: [{ id: 's', name: 'S', location: '', position: { x: 0, y: 0 }, subnetConnections: [], subnets: [{ id: 'n', name: 'N', cidr: '10.0.1.0/24', gateway: '', position: { x: 0, y: 0 }, containers, connections: [] }] }],
    siteConnections: [],
  } as never);
  S().setBackendInfo({ id: 't1', name: 'demo', status: 'deployed', version: 1 });
});

describe('terminals after a page load', () => {
  it('come back as the dock had them, connected whether shown or not', async () => {
    for (const id of ['h1', 'h2']) S().openTerminal({ id, name: id });
    S().setActiveDockTab('term:h1');
    window.dispatchEvent(new Event('pagehide'));
    S().closeAllDockTabs();
    // The backend may not have noticed yet that the page before is gone.
    open(['h3', false], ['h2', false], ['h1', true]);
    await restoreTerminals('t1');
    expect(tabs()).toEqual(['term:h1', 'term:h2', 'term:h3']); // in the order they were in
    expect(S().activeDockTabId).toBe('term:h1');
    expect(vi.mocked(acquireSession).mock.calls).toEqual([['term:h1', 'h1'], ['term:h2', 'h2'], ['term:h3', 'h3']]);
  });

  it('stay in the other tab that shows them, and without their device', async () => {
    open(['h1', true], ['h3', false], ['deleted', false]);
    await restoreTerminals('t1');
    expect(tabs()).toEqual(['term:h3']);
  });

  it('do not turn up in a topology opened meanwhile, and nothing breaks without an answer', async () => {
    open(['h1', false]);
    const done = restoreTerminals('t1');
    S().setBackendInfo({ id: 't2', name: 'other', status: 'deployed', version: 1 });
    await done;
    vi.mocked(api.getOpenTerminals).mockRejectedValue(new Error('offline'));
    await restoreTerminals('t2');
    expect(tabs()).toEqual([]);
  });
});
