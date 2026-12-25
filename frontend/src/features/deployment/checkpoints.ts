// Named checkpoints: save the running lab under a name, go back to one later.
// Both are jobs; statusPolling follows them and hands the finished one to
// `reportCheckpointJob`.
import * as api from '@/api/client';
import { useAppStore } from '@/store';
import { toast } from '@/ui';
import { applyRemoteRecord, saveTopology } from './actions';
import { startPolling } from './statusPolling';

/** Start a job on the open topology; false when it could not start (said so). */
async function start(what: string, request: (id: string) => Promise<api.Job>, status?: 'destroying' | 'deploying'): Promise<boolean> {
  const { backendId: id, setBusy } = useAppStore.getState();
  if (!id) return false;
  setBusy(true);
  try {
    const job = await request(id);
    const st = useAppStore.getState();
    if (status) st.setDeployStatus(status);
    st.setActiveJob(job);
    startPolling(id);
    return true;
  } catch (err) {
    toast.error(what, { description: api.errorMessage(err) });
    return false;
  } finally {
    setBusy(false);
  }
}

/** Save the running lab, and the canvas as it is now, under a name. */
export async function saveCheckpoint(name: string): Promise<boolean> {
  if (useAppStore.getState().dirty && !(await saveTopology())) return false;
  return start('Could not save the checkpoint', (id) => api.saveCheckpoint(id, name));
}

/** Replace the lab, and the canvas's devices and links, with a checkpoint's.
 *  `save` first keeps the current ones (unsaved edits included) as a checkpoint. */
export async function goBackTo(checkpoint: api.Checkpoint, { save }: { save: boolean }): Promise<boolean> {
  const s = useAppStore.getState();
  if (save && s.dirty && !(await saveTopology())) return false;
  const started = await start('Could not go back', (id) => api.restoreCheckpoint(id, checkpoint.id, { save }), s.deployStatus === 'deployed' ? 'destroying' : 'deploying');
  if (started) owed = s.backendId;
  return started;
}

let taking: string | null = null;
/** The topology going back whose restored design the canvas does not show yet. */
let owed: string | null = null;

/** Show the design a checkpoint brought back, over unsaved edits too: going back
 *  replaces them, and undo still has them. Called on each new version, and when
 *  the job is done: a design that was the saved one already has no new version. */
export async function takeRestoredDesign(id: string): Promise<void> {
  if (taking === id) return;
  taking = id;
  try {
    const rec = await api.getTopology(id);
    const st = useAppStore.getState();
    if (st.backendId !== id || (rec.version === st.version && !(owed === id && st.dirty))) return;
    applyRemoteRecord(rec);
    owed = null;
  } catch {
    // The next poll tries again.
  } finally {
    taking = null;
  }
}

/** Say how a checkpoint or restore job ended. */
export function reportCheckpointJob(job: api.Job, action: { label: string; onClick: () => void }): void {
  const name = String(job.params?.name ?? '');
  const restore = job.kind === 'restore';
  if (job.status !== 'succeeded') {
    const { deployStatus, setDeployStatus } = useAppStore.getState();
    setDeployStatus(deployStatus, job.error ?? 'Job failed');
    toast.error(restore ? 'Could not go back' : 'Could not save the checkpoint', { description: job.error ?? undefined, duration: 10000, action });
    return;
  }
  if (!restore) {
    toast.success('Checkpoint saved', { description: name });
    return;
  }
  const fresh = (job.result?.fresh as string[] | undefined)?.length ?? 0;
  if (fresh) toast.warning(`Back to “${name}”`, { description: `${fresh} device${fresh === 1 ? '' : 's'} started without their saved files.`, duration: 10000, action });
  else toast.success(`Back to “${name}”`);
}
