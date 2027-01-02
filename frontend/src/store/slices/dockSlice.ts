import type { DockSlice, DockTab, SliceCreator } from '../types';

/** Close a tab; the one that takes its place is shown. */
function close(s: DockSlice, id: string): void {
  const i = s.dockTabs.findIndex((t) => t.id === id);
  if (i === -1) return;
  s.dockTabs.splice(i, 1);
  if (s.activeDockTabId === id) s.activeDockTabId = (s.dockTabs[i] ?? s.dockTabs[i - 1])?.id ?? null;
}

const terminalTab = (c: { id: string; name: string; ip?: string }): DockTab => ({
  kind: 'terminal', id: terminalTabId(c.id), containerId: c.id, name: c.name, ip: c.ip,
});

/** The bottom dock's tabs: terminals, live captures, traffic runs, monitors. */
export const createDockSlice: SliceCreator<DockSlice> = (set) => ({
  dockTabs: [],
  activeDockTabId: null,
  dockMinimized: false,
  terminalToFocus: null,

  openDockTab: (tab: DockTab) =>
    set((s) => {
      const i = s.dockTabs.findIndex((t) => t.id === tab.id);
      if (i === -1) s.dockTabs.push(tab);
      else s.dockTabs[i] = tab;
      s.activeDockTabId = tab.id;
      s.dockMinimized = false;
    }, false, 'openDockTab'),

  replaceDockTab: (id, tab) =>
    set((s) => {
      // Drop any other tab that already has the new id, then swap in place.
      const tabs = s.dockTabs.filter((t) => t.id === id || t.id !== tab.id);
      const i = tabs.findIndex((t) => t.id === id);
      if (i === -1) tabs.push(tab);
      else tabs[i] = tab;
      s.dockTabs = tabs;
      if (s.activeDockTabId === id || i === -1) s.activeDockTabId = tab.id;
    }, false, 'replaceDockTab'),

  closeDockTab: (id) => set((s) => close(s, id), false, 'closeDockTab'),

  closeAllDockTabs: () => set({ dockTabs: [], activeDockTabId: null }, false, 'closeAllDockTabs'),

  setActiveDockTab: (id, { focus = false } = {}) =>
    set((s) => {
      s.activeDockTabId = id;
      s.dockMinimized = false;
      if (focus) s.terminalToFocus = id;
    }, false, 'setActiveDockTab'),
  setDockMinimized: (dockMinimized) => set({ dockMinimized }, false, 'setDockMinimized'),

  openTerminal: (c, { focus = true } = {}) =>
    set((s) => {
      const id = terminalTabId(c.id);
      if (!s.dockTabs.some((t) => t.id === id)) s.dockTabs.push(terminalTab(c));
      s.activeDockTabId = id;
      s.dockMinimized = false;
      if (focus) s.terminalToFocus = id;
    }, false, 'openTerminal'),

  restoreTerminals: (containers, { active, minimized } = {}) =>
    set((s) => {
      const first = s.dockTabs.length === 0;
      for (const c of containers) if (!s.dockTabs.some((t) => t.id === terminalTabId(c.id))) s.dockTabs.push(terminalTab(c));
      if (!first || !s.dockTabs.length) return; // one is at work in the dock already
      s.activeDockTabId = (s.dockTabs.find((t) => t.id === active) ?? s.dockTabs[s.dockTabs.length - 1]).id;
      s.dockMinimized = !!minimized;
    }, false, 'restoreTerminals'),

  terminalFocused: () => set({ terminalToFocus: null }, false, 'terminalFocused'),

  closeTerminal: (containerId) => set((s) => close(s, terminalTabId(containerId)), false, 'closeTerminal'),
});

export const terminalTabId = (containerId: string) => `term:${containerId}`;
export const captureTabId = (jobId: string) => `cap:${jobId}`;
export const trafficTabId = (jobId?: string | null) => (jobId ? `traffic:${jobId}` : 'traffic:new');
export const monitorTabId = (jobId?: string | null) => (jobId ? `monitor:${jobId}` : 'monitor:new');
export const scenarioTabId = (jobId?: string | null) => (jobId ? `scenario:${jobId}` : 'scenario:new');
export const webuiTabId = (nodeId: string) => `webui:${nodeId}`;
export const datasetTabId = (jobId: string) => `dataset:${jobId}`;
