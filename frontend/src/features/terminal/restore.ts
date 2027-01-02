// After a page reload, or coming back to a topology: the terminals that are still there.
// The backend knows them; what the dock looked like is this browser tab's own.
import * as api from '@/api/client';
import { useAppStore } from '@/store';
import { terminalTabId } from '@/store/slices/dockSlice';
import { locate } from '@/lib/topology';

const KEY = 'ae3gis.dock';

interface Dock {
  topologyId: string;
  /** Devices whose terminal this tab had: its own, even if the backend hasn't noticed yet
   *  that the page before is gone. */
  nodes: string[];
  active: string | null;
  minimized: boolean;
}

function remember(): void {
  const s = useAppStore.getState();
  const nodes = s.dockTabs.flatMap((t) => (t.kind === 'terminal' ? [t.containerId] : []));
  const dock: Dock | null = s.backendId ? { topologyId: s.backendId, nodes, active: s.activeDockTabId, minimized: s.dockMinimized } : null;
  try {
    sessionStorage.setItem(KEY, JSON.stringify(dock));
  } catch {
    /* storage unavailable: the terminals come back all the same */
  }
}

function remembered(topologyId: string): Dock | null {
  try {
    const dock = JSON.parse(sessionStorage.getItem(KEY) ?? 'null') as Dock | null;
    return dock?.topologyId === topologyId ? dock : null;
  } catch {
    return null;
  }
}

window.addEventListener('pagehide', remember);

/** Open the terminals this browser still has on a topology's lab. One that another tab
 *  shows stays there; opening it here by hand takes it over. */
export async function restoreTerminals(topologyId: string): Promise<void> {
  const had = remembered(topologyId);
  let open: api.OpenTerminal[];
  try {
    open = await api.getOpenTerminals(topologyId);
  } catch {
    return; // opening a terminal finds its shell too
  }
  if (!open.length) return;
  const { acquireSession } = await import('./sessions'); // xterm
  const s = useAppStore.getState();
  if (s.backendId !== topologyId) return;
  const back = open.flatMap(({ node_id, shown }) => {
    const hit = shown && !had?.nodes.includes(node_id) ? null : locate(s.topology, node_id);
    return hit?.kind === 'container' ? [hit.container] : [];
  });
  if (!back.length) return;
  // In the order this tab had them; others after those.
  const place = (id: string) => { const i = had?.nodes.indexOf(id) ?? -1; return i < 0 ? Infinity : i; };
  back.sort((a, b) => (place(a.id) < place(b.id) ? -1 : place(a.id) > place(b.id) ? 1 : 0));
  s.restoreTerminals(back, had ?? undefined);
  // Also those not shown yet: a tab that is closed ends its shell.
  for (const c of back) acquireSession(terminalTabId(c.id), c.id);
}
