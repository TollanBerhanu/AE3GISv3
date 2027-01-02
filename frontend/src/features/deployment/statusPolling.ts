// One poller app-wide for GET /runtime: deployment status, the active job
// (with steps), per-node state, and running captures/traffic runs. Polls fast while a job runs, slowly while
// deployed, and stops when there is nothing to watch.
import * as api from '@/api/client';
import { useAppStore, type RuntimeStatus } from '@/store';
import { toast } from '@/ui';
import { refreshFromServer } from './actions';
import { reportCheckpointJob, takeRestoredDesign } from './checkpoints';

const FAST_MS = 1500;
const SLOW_MS = 5000;

let timer: ReturnType<typeof setTimeout> | null = null;
let current: string | null = null;
let lastJobId: string | null = null;
let lastJobKind: string | null = null;

export function stopPolling() {
  if (timer !== null) clearTimeout(timer);
  timer = null;
  current = null;
  lastJobId = null;
  lastJobKind = null;
  useAppStore.getState().setActivity([]);
}

async function tick(topologyId: string) {
  if (current !== topologyId) return;
  let delay = SLOW_MS;
  try {
    const rt = await api.getRuntime(topologyId);
    const st = useAppStore.getState();
    if (st.backendId !== topologyId) { stopPolling(); return; }

    const statuses: Record<string, RuntimeStatus> = {};
    for (const n of rt.nodes) statuses[n.id] = n.state === 'running' ? 'running' : n.state === 'paused' ? 'paused' : 'stopped';
    st.setContainerStatuses(statuses);
    if (JSON.stringify(rt.link_errors ?? {}) !== JSON.stringify(st.linkErrors)) st.setLinkErrors(rt.link_errors ?? {});
    st.setDeployStatus(rt.status as typeof st.deployStatus, st.lastError);
    st.setActiveJob(rt.active_job ?? null);
    st.setActivity(rt.activity ?? []);
    st.setSavedState(rt.saved ?? null);
    if (rt.update_available !== st.updateAvailable) st.setRecordMeta({ updateAvailable: rt.update_available });
    if ((rt.deployed_at ?? null) !== st.deployedAt) st.setDeployedAt(rt.deployed_at ?? null);
    // Captures and traffic runs: poll briskly so their badges come and go on time.
    if (rt.activity?.length) delay = FAST_MS;
    // Saved elsewhere (the agent, another tab): take it when the editor is clean;
    // with unsaved edits keep our version, so the next save reports the conflict
    // instead of silently overwriting the other change.
    // Going back to a checkpoint is our own change, and replaces them.
    const restoring = (rt.active_job?.kind ?? lastJobKind) === 'restore';
    if (rt.version !== st.version) void (restoring ? takeRestoredDesign : refreshFromServer)(topologyId);

    const job = rt.active_job;
    if (job) {
      lastJobId = job.id;
      lastJobKind = job.kind;
      delay = FAST_MS;
    } else if (lastJobId) {
      // The job we were watching finished: report how it ended.
      const finished = await api.getJob(lastJobId).catch(() => null);
      lastJobId = null;
      lastJobKind = null;
      if (finished) useAppStore.getState().setLastJob(finished);
      const details = { label: 'Details', onClick: () => useAppStore.getState().setJobDetailsOpen(true) };
      if (finished && (finished.kind === 'checkpoint' || finished.kind === 'restore')) {
        reportCheckpointJob(finished, details);
        if (finished.kind === 'restore' && finished.status === 'succeeded') void takeRestoredDesign(topologyId);
      } else if (finished?.kind === 'submission') {
        // The copy of a submitted lab: only news when there is none.
        if (finished.status !== 'succeeded') toast.warning('Your instructor didn’t get a copy of your lab', { description: 'It couldn’t be saved. Your work is submitted all the same.', duration: 10000, action: details });
      } else if (finished?.status === 'failed') {
        useAppStore.getState().setDeployStatus(rt.status as typeof st.deployStatus, finished.error ?? 'Job failed');
        toast.error(finished.kind === 'deploy' ? 'Deploy failed' : 'Destroy failed', { description: finished.error ?? undefined, duration: 10000, action: details });
      } else if (finished?.status === 'cancelled') {
        toast.info(finished.kind === 'deploy' ? 'Deploy cancelled' : 'Destroy cancelled', { action: details });
      } else if (finished?.status === 'succeeded') {
        const linkErrors = Object.values(rt.link_errors ?? {});
        if (finished.kind === 'deploy' && linkErrors.length) toast.warning('Deployed without link conditions', { description: linkErrors[0], duration: 10000, action: details });
        else if (finished.kind === 'deploy') toast.success('Deployed', { description: `${rt.nodes.length} nodes running` });
        else if (finished.params?.by && finished.params.by !== st.user?.id) {
          // A student reads who it was, and what became of their work, in `ClassNow`.
          if (st.user?.role !== 'student') toast.info('Somebody else stopped this lab', { description: finished.params.save ? 'It was saved: the next deploy resumes it.' : 'It was not saved.' });
        } else if (finished.params?.save) toast.success('Saved & destroyed', { description: 'The next deploy resumes from the saved state.' });
        else toast.success('Destroyed', { description: 'All containers were removed.' });
      }
    }
    if (!job && rt.status !== 'deployed') { stopPolling(); return; }
  } catch (err) {
    // The topology is gone: e.g. a student's lesson copy, removed when the
    // instructor unpublished the lesson. Stop, and say so once.
    if (err instanceof api.ApiError && err.status === 404) {
      stopPolling();
      if (useAppStore.getState().backendId !== topologyId) return;
      toast.info('This topology is no longer available', {
        description: 'If it was a lesson, your instructor may have unpublished it.',
        duration: 15000,
        action: { label: 'Library', onClick: () => window.location.assign('/') },
      });
      return;
    }
    delay = SLOW_MS; // transient; keep trying
  }
  if (current === topologyId) timer = setTimeout(() => void tick(topologyId), delay);
}

/** Look once at a topology nothing polls; goes on polling if there is something to watch. */
export function checkOnce(topologyId: string) {
  if (current !== topologyId) startPolling(topologyId);
}

/** Start (or restart) polling a topology's runtime. Safe to call repeatedly. */
export function startPolling(topologyId: string) {
  if (timer !== null) clearTimeout(timer);
  current = topologyId;
  timer = setTimeout(() => void tick(topologyId), 0);
}
