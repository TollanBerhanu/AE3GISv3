// "Try with an AI student": the sheet on an exercise, and the go it is about. The server
// runs it, so it goes on with the sheet closed: one loop per exercise follows it, and says
// when it is over if nobody is looking.
import { create } from 'zustand';
import * as api from '@/api/client';
import { useAppStore } from '@/store';
import { toast } from '@/ui';
import { openExercisesPanel } from './actions';

const POLL_MS = 1500;
/** Looks in a row that may fail before it is given up (the server restarts). */
const PATIENCE = 20;

interface AiTryStore {
  /** The exercise whose sheet is open. */
  openId: string | null;
  /** The last look at each; null: never tried. */
  byId: Record<string, api.AiTry | null>;
}

export const useAiTry = create<AiTryStore>()(() => ({ openId: null, byId: {} }));

const put = (id: string, found: api.AiTry | null) => useAiTry.setState((s) => ({ byId: { ...s.byId, [id]: found } }));

/** Open the sheet, on the one at work or the last one's report. */
export async function openAiTry(id: string, title: string): Promise<void> {
  useAiTry.setState({ openId: id });
  try {
    const found = await api.getAiTry(id);
    put(id, found);
    if (found?.running) follow(id, title);
  } catch (err) {
    closeAiTry();
    toast.error("Couldn't read the AI student's report", { description: api.errorMessage(err) });
  }
}
export const closeAiTry = () => useAiTry.setState({ openId: null });

export async function startAiTry(id: string, title: string): Promise<void> {
  try {
    put(id, await api.startAiTry(id));
    follow(id, title);
  } catch (err) { toast.error("Couldn't start the AI student", { description: api.errorMessage(err) }); }
}

export async function stopAiTry(id: string): Promise<void> {
  try { put(id, await api.stopAiTry(id)); } catch (err) { toast.error("Couldn't stop it", { description: api.errorMessage(err) }); }
}

const following = new Set<string>();

function follow(id: string, title: string): void {
  if (following.has(id)) return;
  following.add(id);
  const topologyId = useAppStore.getState().backendId;
  void (async () => {
    let failures = 0;
    while (failures < PATIENCE) {
      await new Promise((resolve) => setTimeout(resolve, POLL_MS));
      try {
        const found = await api.getAiTry(id);
        failures = 0;
        put(id, found);
        if (found?.running) continue;
        if (found && useAiTry.getState().openId !== id) announce(id, title, topologyId, found);
        return;
      } catch (err) {
        if (err instanceof api.ApiError && (err.status === 404 || err.status === 401)) return; // deleted, signed out
        failures += 1;
      }
    }
  })().finally(() => following.delete(id));
}

function announce(id: string, title: string, topologyId: string | null, done: api.AiTry): void {
  const here = useAppStore.getState().backendId === topologyId;
  const says = done.ended === 'problem' ? 'The AI student couldn’t go on' : `The AI student met ${done.met} of ${done.total} goals`;
  toast.info(says, {
    description: title,
    duration: 12_000,
    action: here ? { label: 'Read the report', onClick: () => { openExercisesPanel(id); void openAiTry(id, title); } } : undefined,
  });
}
