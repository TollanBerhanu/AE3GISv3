import { beforeEach, describe, expect, it } from 'vitest';
import { useAppStore } from '@/store';
import { monitorTabId, scenarioTabId, webuiTabId } from '@/store/slices/dockSlice';

const st = () => useAppStore.getState();

describe('dock slice', () => {
  beforeEach(() => useAppStore.setState({ dockTabs: [], activeDockTabId: null, dockMinimized: false }));

  it('terminal wrappers open one tab per container and focus it', () => {
    st().setDockMinimized(true);
    st().openTerminal({ id: 'h1', name: 'Host 1', ip: '10.0.0.5' });
    st().openTerminal({ id: 'h2', name: 'Host 2' });
    st().openTerminal({ id: 'h1', name: 'Host 1' });
    expect(st().dockTabs.map((t) => t.id)).toEqual(['term:h1', 'term:h2']);
    expect(st().activeDockTabId).toBe('term:h1');
    expect(st().dockMinimized).toBe(false);
    st().closeTerminal('h1');
    expect(st().dockTabs.map((t) => t.id)).toEqual(['term:h2']);
    expect(st().activeDockTabId).toBe('term:h2');
  });

  it('shows the neighbour of a closed tab', () => {
    for (const id of ['h1', 'h2', 'h3']) st().openTerminal({ id, name: id });
    st().setActiveDockTab('term:h2');
    st().closeDockTab('term:h2');
    expect(st().activeDockTabId).toBe('term:h3');
    st().closeDockTab('term:h3');
    expect(st().activeDockTabId).toBe('term:h1');
    st().closeDockTab('term:h1');
    expect(st().activeDockTabId).toBeNull();
  });

  it('puts the keyboard in a terminal one opens, not in one a tutorial types into', () => {
    useAppStore.setState({ terminalToFocus: null });
    st().openTerminal({ id: 'h1', name: 'h1' }, { focus: false });
    expect(st().terminalToFocus).toBeNull();
    st().openTerminal({ id: 'h1', name: 'h1' });
    expect(st().terminalToFocus).toBe('term:h1');
  });

  it('brings terminals back as the dock had them, without the keyboard', () => {
    useAppStore.setState({ terminalToFocus: null });
    const [h1, h2] = ['h1', 'h2'].map((id) => ({ id, name: id }));
    st().restoreTerminals([h1, h2], { active: 'term:h1', minimized: true });
    expect([st().activeDockTabId, st().dockMinimized, st().terminalToFocus]).toEqual(['term:h1', true, null]);
    st().openTerminal(h2);
    st().restoreTerminals([h1, { id: 'h3', name: 'h3' }]); // at work already: only what is missing
    expect(st().dockTabs.map((t) => t.id)).toEqual(['term:h1', 'term:h2', 'term:h3']);
    expect([st().activeDockTabId, st().dockMinimized]).toEqual(['term:h2', false]);
  });

  it('mixes tab kinds and replaces the new-run form with its run', () => {
    st().openDockTab({ kind: 'capture', id: 'cap:j1', jobId: 'j1', title: 'r1 eth1' });
    st().openDockTab({ kind: 'traffic', id: 'traffic:new', jobId: null, title: 'New traffic run' });
    st().replaceDockTab('traffic:new', { kind: 'traffic', id: 'traffic:j2', jobId: 'j2', title: 'baseline' });
    expect(st().dockTabs.map((t) => t.id)).toEqual(['cap:j1', 'traffic:j2']);
    expect(st().activeDockTabId).toBe('traffic:j2');
    // Re-opening updates a tab in place rather than duplicating it.
    st().openDockTab({ kind: 'capture', id: 'cap:j1', jobId: 'j1', title: 'renamed' });
    expect(st().dockTabs).toHaveLength(2);
    expect(st().dockTabs[0]).toMatchObject({ title: 'renamed' });
    st().closeDockTab('traffic:j2');
    expect(st().activeDockTabId).toBe('cap:j1');
  });

  it('opens a monitor form with its seed and swaps in the monitor', () => {
    st().openDockTab({ kind: 'monitor', id: monitorTabId(null), jobId: null, title: 'New monitor', seed: { nodes: ['h1'], nonce: 1 } });
    expect(st().dockTabs[0]).toMatchObject({ id: 'monitor:new', seed: { nodes: ['h1'] } });
    st().replaceDockTab('monitor:new', { kind: 'monitor', id: monitorTabId('m1'), jobId: 'm1', title: 'idle' });
    expect(st().dockTabs.map((t) => t.id)).toEqual(['monitor:m1']);
    expect(st().activeDockTabId).toBe('monitor:m1');
  });
});

describe('dock slice — scenario tabs', () => {
  const S = () => useAppStore.getState();
  beforeEach(() => useAppStore.setState({ dockTabs: [], activeDockTabId: null, dockMinimized: false }));

  it('opens the authoring tab once and a separate run tab per run', () => {
    S().openDockTab({ kind: 'scenario', id: scenarioTabId(null), jobId: null, title: 'Scenarios' });
    S().openDockTab({ kind: 'scenario', id: scenarioTabId(null), jobId: null, title: 'Scenarios' });
    S().openDockTab({ kind: 'scenario', id: scenarioTabId('j9'), jobId: 'j9', title: 'Phase run' });
    expect(S().dockTabs.map((t) => t.id)).toEqual(['scenario:new', 'scenario:j9']);
    expect(S().activeDockTabId).toBe('scenario:j9');
  });
});

describe('dock slice — web UI tabs', () => {
  const S = () => useAppStore.getState();
  beforeEach(() => useAppStore.setState({ dockTabs: [], activeDockTabId: null, dockMinimized: false }));
  it('opens one web-UI tab per node and focuses it', () => {
    S().openDockTab({ kind: 'webui', id: webuiTabId('process-sim'), nodeId: 'process-sim', title: 'process-sim · web' });
    S().openDockTab({ kind: 'webui', id: webuiTabId('process-sim'), nodeId: 'process-sim', title: 'process-sim · web' });
    expect(S().dockTabs.map((t) => t.id)).toEqual(['webui:process-sim']);
    expect(S().activeDockTabId).toBe('webui:process-sim');
  });

  it('closes every tab when another topology opens', async () => {
    const { createNewTopology } = await import('@/features/deployment/actions');
    st().openTerminal({ id: 'h1', name: 'Host 1' });
    createNewTopology();
    expect(st().dockTabs).toEqual([]);
    expect(st().activeDockTabId).toBeNull();
  });
});
