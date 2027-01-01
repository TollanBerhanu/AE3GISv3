// Exercise actions: plain functions over the store and the API, callable from
// the panel, the top bar and ⌘K. The server holds everything: a try, its clock
// and its goals survive a reload, and a setup or check is polled until it is done.
import * as api from '@/api/client';
import { startPolling } from '@/features/deployment/statusPolling';
import { useAppStore } from '@/store';
import { toast } from '@/ui';
import { cleaned, draftDirty, fromFile, inputOf, newExercise, runningExercise, toFile } from './model';

const BUSY_MS = 700;

/** Opens on the exercise in progress, if there is one. */
export function openExercisesPanel(): void {
  const st = useAppStore.getState();
  if (st.exercisesOpen) return;
  const running = runningExercise(st.exercises);
  if (running) st.setActiveExercise(running.id);
  st.setExercisesOpen(true);
}

/** Load the open topology's exercises (again). Quiet: a failure keeps what is shown. */
export async function loadExercises(topologyId: string): Promise<void> {
  try {
    const found = await api.listExercises(topologyId);
    if (useAppStore.getState().backendId !== topologyId) return;
    useAppStore.getState().setExercises(topologyId, found);
    for (const e of found) if (e.busy) void untilDone(topologyId, e.id);
  } catch { /* the next refresh tries again */ }
}

const waiting = new Map<string, Promise<void>>();

/** Follow a setup or check until it is done. One loop per exercise. */
function untilDone(topologyId: string, id: string): Promise<void> {
  const known = waiting.get(id);
  if (known) return known;
  const loop = (async () => {
    let failures = 0;
    for (;;) {
      await new Promise((resolve) => setTimeout(resolve, BUSY_MS));
      if (useAppStore.getState().backendId !== topologyId) return;
      const view = await api.getExercise(topologyId, id).catch(() => null);
      // The server restarting under us: give it a while, then show what we have.
      if (!view && ++failures > 20) {
        const last = useAppStore.getState().exercises.find((e) => e.id === id);
        if (last) useAppStore.getState().putExercise(topologyId, { ...last, busy: null, problem: 'The server stopped answering. Try again' });
        return;
      }
      if (!view) continue;
      useAppStore.getState().putExercise(topologyId, view);
      if (!view.busy) return;
    }
  })().finally(() => waiting.delete(id));
  waiting.set(id, loop);
  return loop;
}

type Call = (topologyId: string, id: string) => Promise<api.ExerciseView>;

/** Do something to a try, and wait for what it started. */
async function act(id: string, call: Call, failed: string): Promise<boolean> {
  const topologyId = useAppStore.getState().backendId;
  if (!topologyId) return false;
  try {
    const view = await call(topologyId, id);
    useAppStore.getState().putExercise(topologyId, view);
    if (view.busy) await untilDone(topologyId, id);
    return true;
  } catch (err) {
    toast.error(failed, { description: api.errorMessage(err) });
    // Submitted in another tab, or changed by the instructor: show what holds now.
    void loadExercises(topologyId);
    return false;
  }
}

export async function startExercise(id: string): Promise<boolean> {
  if (!(await act(id, api.startExercise, "Couldn't start the exercise"))) return false;
  // Preparing the lab ends what another exercise had running in it: that one says so now.
  const { backendId, exercises } = useAppStore.getState();
  if (backendId && exercises.find((e) => e.id === id)?.has_setup) void loadExercises(backendId);
  return true;
}
export const checkWork = (id: string) => act(id, api.checkExercise, "Couldn't check your work");
/** Ends the try, unless the last look at the lab finds something to tell first
 *  (`anyway` skips that question). Whether it is submitted; null when the call failed. */
export async function submitExercise(id: string, anyway: boolean): Promise<boolean | null> {
  if (!(await act(id, (t, e) => api.submitExercise(t, e, anyway), "Couldn't submit"))) return null;
  const st = useAppStore.getState();
  const submitted = !!st.exercises.find((e) => e.id === id)?.current_try?.submitted_at;
  // The lab is being copied for the instructor: look now, not at the next slow poll.
  if (submitted && st.backendId && st.deployStatus === 'deployed') startPolling(st.backendId);
  return submitted;
}
export const openHint = (id: string, goalId: string) => act(id, (t, e) => api.openGoalHint(t, e, goalId), "Couldn't open the hint");
export const answerGoal = (id: string, goalId: string, answer: string) =>
  act(id, (t, e) => api.answerGoal(t, e, goalId, answer), "Couldn't send your answer");

// ── writing them ──

/** Open the form: on an exercise, or a new one. An unsaved one being written stays. */
export async function editExercise(id: string | null): Promise<void> {
  const st = useAppStore.getState();
  const draft = st.exerciseDraft;
  if (draft && draft.id === id) return;
  if (draftDirty(draft)) {
    toast.info(`“${draft!.value.title || 'New exercise'}” has unsaved changes`, { description: 'Save or cancel it first.' });
    return;
  }
  if (id === null) {
    const value = newExercise();
    st.setExerciseDraft({ id: null, version: 0, value, opened: value });
    return;
  }
  try {
    const ex = await api.getExerciseDetail(id);
    const value = inputOf(ex);
    useAppStore.getState().setExerciseDraft({ id, version: ex.version, value, opened: value });
  } catch (err) {
    toast.error("Couldn't open the exercise", { description: api.errorMessage(err) });
  }
}

/** Save what is in the form and show it as students see it. */
export async function saveExerciseDraft(): Promise<boolean> {
  const { backendId, exerciseDraft: draft } = useAppStore.getState();
  if (!backendId || !draft) return false;
  const body = cleaned(draft.value);
  try {
    const saved = draft.id ? await api.updateExercise(draft.id, body, draft.version) : await api.createExercise(backendId, body);
    const st = useAppStore.getState();
    st.setExerciseDraft(null);
    await loadExercises(backendId);
    st.setActiveExercise(saved.id);
    return true;
  } catch (err) {
    toast.error("Couldn't save the exercise", { description: api.errorMessage(err) });
    return false;
  }
}

export async function deleteExercise(id: string): Promise<void> {
  const topologyId = useAppStore.getState().backendId;
  try {
    await api.deleteExercise(id);
    useAppStore.getState().setActiveExercise(null);
    if (topologyId) await loadExercises(topologyId);
  } catch (err) {
    toast.error("Couldn't delete the exercise", { description: api.errorMessage(err) });
  }
}

/** Every exercise of the topology in a file of its own: the exported topology
 *  leaves them out, because it is what students may get and they hold the answers. */
export async function exportExercises(): Promise<void> {
  const { exercises, topology } = useAppStore.getState();
  try {
    const all = await Promise.all(exercises.map((e) => api.getExerciseDetail(e.id)));
    const name = topology.name || 'topology';
    const url = URL.createObjectURL(new Blob([toFile(name, all.map(inputOf))], { type: 'application/json' }));
    const a = document.createElement('a');
    a.href = url;
    a.download = `${name.replace(/[^\w.-]+/g, '_')}-exercises.json`;
    a.click();
    URL.revokeObjectURL(url);
  } catch (err) {
    toast.error("Couldn't export the exercises", { description: api.errorMessage(err) });
  }
}

export async function importExercises(file: File): Promise<void> {
  const topologyId = useAppStore.getState().backendId;
  if (!topologyId) return;
  let done = 0;
  try {
    const found = fromFile(await file.text());
    for (const ex of found) {
      await api.createExercise(topologyId, ex);
      done += 1;
    }
    toast.success(`Added ${done} exercise${done === 1 ? '' : 's'}`);
  } catch (err) {
    toast.error("Couldn't import every exercise", { description: `${done} added. ${api.errorMessage(err)}` });
  }
  await loadExercises(topologyId);
}
