// Save / load / deploy / destroy / export. Plain functions over the store so
// any component (top bar, command palette, hotkeys) can call them.
import * as api from '@/api/client';
import { takeText, useAppStore } from '@/store';
import { fileName, saveFile } from '@/lib/download';
import { toast } from '@/ui';
import { disposeAllSessions } from '@/features/terminal/registry';
import { restoreTerminals } from '@/features/terminal/restore';
import { startPolling, stopPolling } from './statusPolling';
import { linkSyncInFlight } from './linkSync';
import { runningExercise } from '@/features/exercises/model';
import { rewritten } from '@/features/tutorials/model';

async function withBusy<T>(fn: () => Promise<T>): Promise<T> {
  useAppStore.getState().setBusy(true);
  try {
    return await fn();
  } finally {
    useAppStore.getState().setBusy(false);
  }
}

function applyRecord(rec: api.TopologyRecord) {
  const st = useAppStore.getState();
  st.setBackendInfo({ id: rec.id, name: rec.name, status: rec.status, version: rec.version });
  st.setDiagnostics(rec.diagnostics ?? []);
  st.setSavedState(rec.saved ?? null);
  st.setRecordMeta({
    owner: rec.owner ?? null,
    published: rec.published ?? false,
    sourceId: rec.source_id ?? null,
    lessonUpdate: rec.update ?? null,
    submission: rec.submission ?? null,
  });
}

/** The topology is gone: forget it, or the editor would go on asking for it. */
export function forgetTopology(id: string): void {
  if (useAppStore.getState().backendId === id) createNewTopology();
}

/** A student opening someone else's (published) topology works on their own
 *  copy of it; everyone else opens the topology itself. */
function isOthersForStudent(rec: api.TopologyRecord): boolean {
  const user = useAppStore.getState().user;
  return user?.role === 'student' && rec.owner?.id !== user.id;
}

/** Save the current topology; returns its backend id (assigned on first save) or null on failure. */
export async function saveTopology(name?: string): Promise<string | null> {
  await linkSyncInFlight();
  return withBusy(async () => {
    const s = useAppStore.getState();
    const displayName = name || s.topology.name || s.backendName || 'Untitled topology';
    try {
      const rec = s.backendId
        ? await api.updateTopology(s.backendId, { name: displayName, data: s.topology, version: s.version })
        : await api.createTopology(displayName, s.topology);
      applyRecord(rec);
      const st = useAppStore.getState();
      if (st.topology.name !== rec.name) st.setTopologyMeta({ name: rec.name });
      st.markClean();
      const errors = (rec.diagnostics ?? []).filter((d) => d.severity === 'error').length;
      const behind = rec.copies_behind ?? 0;
      const said = [rec.name];
      if (errors) said.push(`${errors} issue${errors === 1 ? '' : 's'} to fix before deploying`);
      if (behind) said.push(`${behind === 1 ? '1 student has a copy and keeps it' : `${behind} students have a copy and keep it`} as it is until they take the new version`);
      toast.success('Saved', { description: said.join(' · '), duration: behind ? 6000 : 1800 });
      return rec.id;
    } catch (err) {
      if (err instanceof api.ApiError && err.code === 'version_conflict' && s.backendId) {
        const id = s.backendId;
        toast.error('Changed elsewhere', {
          description: 'This topology was saved by someone else since you loaded it.',
          duration: 10000,
          action: { label: 'Reload', onClick: () => void loadTopology(id) },
        });
        return null;
      }
      toast.error('Save failed', { description: api.errorMessage(err) });
      return null;
    }
  });
}

/** Take the server's copy of the open topology (the agent, or another tab,
 *  changed it) as one undoable step, keeping the view where it is. */
export function applyRemoteRecord(rec: api.TopologyRecord) {
  const st = useAppStore.getState();
  if (st.backendId !== rec.id) return;
  st.applyRemoteTopology(rec.data);
  applyRecord(rec);
}

let refreshing: string | null = null;

/** Fetch the open topology and take it (`applyRemoteRecord`) unless the editor
 *  has unsaved changes, which are never overwritten: then say so instead. */
export async function refreshFromServer(id: string, { notifyIfDirty = true } = {}): Promise<boolean> {
  const st = useAppStore.getState();
  // Our own link change arriving is no change from elsewhere.
  if (st.backendId !== id || refreshing === id || linkSyncInFlight()) return false;
  if (st.dirty) {
    if (notifyIfDirty) notifyChangedElsewhere(id);
    return false;
  }
  refreshing = id;
  try {
    const rec = await api.getTopology(id);
    const now = useAppStore.getState();
    if (now.backendId !== id || now.dirty || rec.version <= (now.version ?? 0)) return false;
    applyRemoteRecord(rec);
    return true;
  } catch {
    return false;
  } finally {
    refreshing = null;
  }
}

/** The saved topology changed under unsaved edits: offer to reload (discards them). */
export function notifyChangedElsewhere(id: string) {
  toast.warning('Changed elsewhere', {
    id: `changed-elsewhere:${id}`,
    description: 'This topology was saved elsewhere since you loaded it. Reloading discards your unsaved changes.',
    duration: 15000,
    action: { label: 'Reload', onClick: () => void loadTopology(id) },
  });
}

/** Load a topology into the editor; returns the id actually loaded (a student
 *  opening a published topology gets their copy's), null when it can't be had,
 *  or undefined when nobody answered (the app then waits for the server). */
export async function loadTopology(id: string): Promise<string | null | undefined> {
  return withBusy(async () => {
    try {
      let rec = await api.getTopology(id);
      if (isOthersForStudent(rec)) rec = await api.copyTopology(rec.id);
      const s = useAppStore.getState();
      stopPolling();
      s.clearSelection();
      s.collapseAll();
      if (s.backendId !== rec.id) { disposeAllSessions(); s.closeAllDockTabs(); s.resetTutorialSession(); s.resetDatasetSession(); s.resetExerciseSession(); }
      s.loadTopology(rec.data);
      applyRecord(rec);
      s.clearContainerStatuses();
      s.setActiveJob(null);
      if (rec.status !== 'idle') startPolling(rec.id);
      if (rec.status === 'deployed') void restoreTerminals(rec.id);
      return rec.id;
    } catch (err) {
      if (api.isUnreachable(err)) {
        useAppStore.getState().setAuth({ authStatus: 'unreachable' });
        return undefined;
      }
      toast.error('Could not load topology', { description: api.errorMessage(err) });
      return null;
    }
  });
}

/** Forget the edits since the last save, an exercise being written included: the
 *  topology stays in memory, and opening it again would bring them back. */
export function discardEdits(): void {
  const st = useAppStore.getState();
  st.setExerciseDraft(null);
  if (!st.dirty) return;
  if (!st.backendId) st.newTopology();
  else if (st.savedTopology) st.loadTopology(st.savedTopology);
  else void loadTopology(st.backendId);
}

export async function deployTopology(): Promise<void> {
  const s = useAppStore.getState();
  if (!s.backendId) return;
  if (s.dirty && !(await saveTopology())) return;
  const id = s.backendId;
  await withBusy(async () => {
    try {
      const job = await api.deployTopology(id);
      const st = useAppStore.getState();
      st.setDeployStatus('deploying');
      st.setActiveJob(job);
      startPolling(id);
    } catch (err) {
      if (err instanceof api.ApiError && err.code === 'validation_failed') {
        const diags = (err.data.diagnostics as api.Diagnostic[] | undefined) ?? [];
        useAppStore.getState().setDiagnostics(diags);
        const errors = diags.filter((d) => d.severity === 'error').length;
        toast.error('Fix the design first', { description: `${errors} error${errors === 1 ? '' : 's'} listed under Issues in the inspector.` });
        return;
      }
      if (err instanceof api.ApiError && err.code === 'lab_limit') {
        toast.error('Lab limit reached', { description: err.message, duration: 10000 });
        return;
      }
      if (err instanceof api.ApiError && (err.code === 'bad_state' || err.code === 'job_active')) {
        // Deployed (or being destroyed) from another tab: show that instead.
        toast.info(err.code === 'job_active' ? 'This lab is being started or stopped already, from another tab or by someone else' : 'The lab was already changed from another tab or by someone else');
        startPolling(id);
        return;
      }
      toast.error('Deploy failed', { description: api.errorMessage(err) });
    }
  });
}

/** Read what the instructor rewrote: the lesson's new text in the student's copy, the
 *  tutorial open where it changed. The lab, the drawing and unsaved edits stay as they are,
 *  and an exercise someone is at stays open. */
export async function showNewText(): Promise<boolean> {
  const id = useAppStore.getState().backendId;
  if (!id) return false;
  const parts = useAppStore.getState().lessonUpdate?.parts ?? [];
  await linkSyncInFlight();
  return withBusy(async () => {
    refreshing = id; // the version this makes is no change from elsewhere
    try {
      const rec = await api.takeLessonText(id);
      if (useAppStore.getState().backendId !== id) return false;
      const st = useAppStore.getState();
      const marks = rewritten(st.topology.tutorials, rec.data.tutorials);
      const at = rec.data.tutorials?.find((t) => t.cells?.some((c) => marks[c.id]));
      takeText(rec.data);
      applyRecord(rec);
      const show = () => {
        st.setTutorialsOpen(true);
        if (at) st.openTutorial(at.id);
        useAppStore.setState({ rewrittenCells: marks });
      };
      const working = st.exercisesOpen && !!runningExercise(st.exercises);
      if (!working && parts.includes('tutorials')) show();
      const n = Object.keys(marks).length;
      toast.success('You have the new text', {
        description: `${n ? `${n} ${n === 1 ? 'note or step is' : 'notes and steps are'} marked in “${at!.title}”. ` : ''}Your lab and your work are as they were.`,
        action: working && at ? { label: 'Show', onClick: show } : undefined,
      });
      return true;
    } catch (err) {
      toast.error('Could not get the new text', { description: api.errorMessage(err) });
      return false;
    } finally {
      refreshing = null;
    }
  });
}

/** Start a student's copy again from the lesson as it is now. A lab that is up is stopped
 *  first, without saving: one job on the server, so closing the tab doesn't leave it half
 *  done (`statusPolling` opens the new version when it is over). */
export async function getNewVersion(): Promise<void> {
  const id = useAppStore.getState().backendId;
  if (!id) return;
  const failed = (err: unknown) => toast.error('Could not get the new version', { description: api.errorMessage(err) });
  await withBusy(async () => {
    if (useAppStore.getState().deployStatus !== 'deployed') {
      try {
        openNewVersion(await api.resetTopology(id));
        return;
      } catch (err) {
        // Up after all: started elsewhere, or what a failed deploy left behind.
        if (!(err instanceof api.ApiError && err.code === 'bad_state')) { failed(err); return; }
      }
    }
    try {
      const job = await api.destroyTopology(id, { reset: true });
      const st = useAppStore.getState();
      st.setDeployStatus('destroying');
      st.setActiveJob(job);
      startPolling(id, job);
    } catch (err) {
      failed(err);
    }
  });
}

/** Show a copy that just started again from its lesson; what was edited in it is gone. */
export function openNewVersion(rec: api.TopologyRecord): void {
  const st = useAppStore.getState();
  if (st.backendId !== rec.id) return;
  stopPolling();
  st.clearSelection();
  st.loadTopology(rec.data);
  applyRecord(rec);
  toast.success('You have the new version', { description: 'Deploy the lab when you are ready.' });
}

/** Ask how to stop the lab: keep it running, save & destroy, or destroy. */
export function requestDestroy(): void {
  useAppStore.getState().setDestroyDialogOpen(true);
}

/** `save`: commit every node first so the next deploy resumes where it left off. */
export async function destroyTopology(opts: { save?: boolean } = {}): Promise<void> {
  const s = useAppStore.getState();
  if (!s.backendId) return;
  const id = s.backendId;
  await withBusy(async () => {
    try {
      const job = await api.destroyTopology(id, opts);
      const st = useAppStore.getState();
      st.setDeployStatus('destroying');
      st.setActiveJob(job);
      startPolling(id);
    } catch (err) {
      toast.error('Destroy failed', { description: api.errorMessage(err) });
    }
  });
}

/** Forget the saved lab state (removes its images). */
export async function discardSavedState(): Promise<boolean> {
  const s = useAppStore.getState();
  if (!s.backendId) return false;
  const id = s.backendId;
  return withBusy(async () => {
    try {
      await api.discardSavedState(id);
      useAppStore.getState().setSavedState(null);
      return true;
    } catch (err) {
      toast.error('Could not discard the saved state', { description: api.errorMessage(err) });
      return false;
    }
  });
}

/** Deploy from the catalog images, discarding the saved state first. */
export async function deployFresh(): Promise<void> {
  if (await discardSavedState()) await deployTopology();
}

/** Start an unsaved draft in the editor. */
export function createNewTopology(name?: string): void {
  const s = useAppStore.getState();
  stopPolling();
  s.clearSelection();
  s.collapseAll();
  disposeAllSessions();
  s.clearBackend();
  s.closeAllDockTabs();
  s.resetTutorialSession();
  s.resetDatasetSession();
  s.resetExerciseSession();
  s.newTopology(name);
}

/** The design file as the editor sees it (frontend JSON, re-importable). */
export function exportDesignJson(): void {
  const s = useAppStore.getState();
  const name = s.topology.name || s.backendName || 'topology';
  const payload = { name, description: s.topology.description ?? 'Exported from AE3GIS.', topology: s.topology };
  saveFile(`${fileName(name)}.json`, JSON.stringify(payload, null, 2), 'application/json');
}

/** Server-rendered lab representations (need a saved topology). */
export async function exportLab(format: api.ExportFormat): Promise<void> {
  const s = useAppStore.getState();
  if (!s.backendId) { toast.info('Save the topology first.'); return; }
  try {
    await api.downloadExport(s.backendId, format);
  } catch (err) {
    toast.error('Export failed', { description: api.errorMessage(err) });
  }
}

export const exportTopologyJson = exportDesignJson;
