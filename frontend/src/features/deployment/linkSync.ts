// A running lab takes link conditions over as they are edited, without a save:
// whenever they differ from the saved design (an edit, undo, redo), just those are
// saved and applied, and every other unsaved change stays unsaved.
import { useEffect } from 'react';
import * as api from '@/api/client';
import { conditionChanges } from '@/lib/linkConditions';
import { useAppStore } from '@/store';
import { useAppShallow } from '@/store/selectors';
import { toast } from '@/ui';

const DEBOUNCE_MS = 200;

let inflight: Promise<void> | null = null;

/** The change being sent, if one is: a save waits for it, so versions never cross. */
export function linkSyncInFlight(): Promise<void> | null {
  return inflight;
}

async function push(): Promise<void> {
  const { backendId, version, topology, savedTopology, busy } = useAppStore.getState();
  // A save in progress carries the conditions itself.
  if (!backendId || !savedTopology || busy) return;
  const changes = conditionChanges(savedTopology, topology);
  if (!Object.keys(changes).length) return;
  try {
    const out = await api.setLinkConditions(backendId, changes);
    const st = useAppStore.getState();
    if (st.backendId !== backendId) return;
    // Any other jump means someone else saved too: polling notices and handles that.
    if (version !== null && out.version === version + 1) st.setVersion(out.version);
    st.markConditionsSaved(changes);
  } catch (err) {
    toast.error('Could not change the link', { description: api.errorMessage(err) });
  }
}

export async function syncLinkConditions(): Promise<void> {
  while (inflight) await inflight;
  inflight = push().finally(() => { inflight = null; });
  await inflight;
}

/** Keeps the running lab's links in step with the open topology. */
export function useLinkSync() {
  const { topology, savedTopology, deployed } = useAppShallow((s) => ({
    topology: s.topology,
    savedTopology: s.savedTopology,
    deployed: s.deployStatus === 'deployed' && !!s.backendId,
  }));
  useEffect(() => {
    if (!deployed || !savedTopology || topology === savedTopology) return;
    if (!Object.keys(conditionChanges(savedTopology, topology)).length) return;
    const t = window.setTimeout(() => void syncLinkConditions(), DEBOUNCE_MS);
    return () => window.clearTimeout(t);
  }, [topology, savedTopology, deployed]);
}
