import { arrangeQuietly, useAppStore } from '@/store';
import type { Scope } from '@/lib/topology';
import { project } from '../projection';
import { makeRoom } from './makeRoom';

/** Opens cards in place, one after the other, and moves what would end up under them. */
export function expandInPlace(ids: readonly string[], scope: Scope, readOnly = false): void {
  const look = () => { const st = useAppStore.getState(); return project({ topology: st.topology, scope, expanded: st.expanded }).nodes; };
  for (const id of ids) {
    if (useAppStore.getState().expanded[id]) continue;
    const before = look();
    useAppStore.getState().setExpanded([id], true);
    if (readOnly) continue;
    // Moved neighbours can make the group around them grow: again, until it all fits.
    for (let i = 0; i < 4; i += 1) {
      const moves = makeRoom(before, look());
      if (!moves.length) break;
      arrangeQuietly(() => useAppStore.getState().moveNodes(moves));
    }
  }
}
