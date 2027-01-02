// The lesson updates a student closed without taking them, in this browser: each stays
// out of the way until the lesson changes again (its id is another one then).
const KEY = 'ae3gis.updates-closed';
/** Topologies remembered; the one closed longest ago goes first. */
const KEEP = 50;

function stored(): Record<string, string> {
  try { return (JSON.parse(localStorage.getItem(KEY) ?? '{}') as Record<string, string> | null) ?? {}; } catch { return {}; }
}

function store(closed: Record<string, string>): void {
  try { localStorage.setItem(KEY, JSON.stringify(closed)); } catch { /* shown again next time */ }
}

export const isClosed = (topologyId: string, updateId: string): boolean => stored()[topologyId] === updateId;

export function closeUpdate(topologyId: string, updateId: string): void {
  const closed = stored();
  delete closed[topologyId]; // so that it goes to the end
  closed[topologyId] = updateId;
  store(Object.fromEntries(Object.entries(closed).slice(-KEEP)));
}

/** Nothing to take any more: the same news is news again, should it come back (an older
 *  checkpoint). */
export function forgetClosed(topologyId: string): void {
  const closed = stored();
  if (!(topologyId in closed)) return;
  delete closed[topologyId];
  store(closed);
}
