// Exercise actions: plain functions over the store and the API, callable from
// the panel, the top bar and ⌘K. The server holds everything: a try, its clock
// and its goals survive a reload, and a setup or check is polled until it is done.
import * as api from '@/api/client';
import type { ExerciseDetail, ExerciseInput } from '@/api/client';
import { startPolling } from '@/features/deployment/statusPolling';
import { nodesOf } from '@/features/monitor/selection';
import { useAppStore } from '@/store';
import { fileName, saveFile } from '@/lib/download';
import { toast } from '@/ui';
import { forgetAnswers, saveAnswers } from './answers';
import { cleaned, draftDirty, fromFile, inputOf, missesDevices, newExercise, phaseOf, runningExercise, same, toFile, wholeExercise } from './model';

const BUSY_MS = 700;

/** Opens on the exercise in progress, if there is one; `id`: on that one, open or not. */
export function openExercisesPanel(id?: string): void {
  const st = useAppStore.getState();
  if (id) st.setActiveExercise(id);
  if (id) st.setExercisesOpen(true);
  if (id || st.exercisesOpen) return;
  const running = runningExercise(st.exercises);
  if (running) st.setActiveExercise(running.id);
  st.setExercisesOpen(true);
}

// Counts what calls brought back, so a list read before one of them never
// undoes it on screen (an answer just saved, a goal just met).
let changes = 0;
function show(topologyId: string, view: api.ExerciseView): void {
  changes += 1;
  const st = useAppStore.getState();
  // Whatever brings the new version says so: the next list is compared with this one.
  const was = st.exercisesFor === topologyId ? st.exercises.filter((e) => e.id === view.id) : [];
  if (st.user?.role === 'student') sayWhatChanged(was, [view]);
  st.putExercise(topologyId, view);
}

/** Their instructor edited, or removed, what they are in the middle of: without a word,
 *  a goal that opens again looks like the app's mistake. */
function sayWhatChanged(before: api.ExerciseView[], now: api.ExerciseView[]): void {
  for (const was of before) {
    if (phaseOf(was) !== 'running') continue;
    const is = now.find((e) => e.id === was.id);
    if (!is) toast.info(`Your instructor removed “${was.title}”`, { duration: 15_000 });
    else if (is.version > was.version) {
      toast.info(`Your instructor changed “${is.title}”`, { duration: 15_000, description: 'Read it again. A goal that now asks for something else is open again.' });
    }
  }
}

/** Load the open topology's exercises (again). Quiet: a failure keeps what is shown. */
export async function loadExercises(topologyId: string): Promise<void> {
  try {
    let before = changes;
    let found = await api.listExercises(topologyId);
    for (let i = 0; i < 2 && before !== changes; i += 1) {
      before = changes;
      found = await api.listExercises(topologyId);
    }
    const st = useAppStore.getState();
    if (st.backendId !== topologyId) return;
    if (st.exercisesFor === topologyId && st.user?.role === 'student') sayWhatChanged(st.exercises, found);
    st.setExercises(topologyId, found);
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
        if (last) show(topologyId, { ...last, busy: null, problem: 'The server stopped answering. Try again' });
        return;
      }
      if (!view) continue;
      show(topologyId, view);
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
    show(topologyId, view);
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
  const before = useAppStore.getState();
  const known = before.exercises.find((e) => e.id === id);
  // Preparing the lab again goes on with the same try; anything else is a new one.
  if (before.backendId && known && phaseOf(known) !== 'running') forgetAnswers(before.backendId, id);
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
  const topologyId = useAppStore.getState().backendId;
  if (topologyId && !(await saveAnswers(topologyId, id))) {
    toast.error("Couldn't submit", { description: "An answer isn't saved yet, because the server can't be reached. Try again in a moment." });
    return null;
  }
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

/** One that saves by itself (`answers.ts` decides when, and tries again). Only
 *  the server saying no is worth a message: the box may be about to close. */
export async function sendAnswer(topologyId: string, id: string, goalId: string, answer: string, leaving: boolean): Promise<void> {
  try {
    show(topologyId, await api.answerGoal(topologyId, id, goalId, answer, leaving));
  } catch (err) {
    if (err instanceof api.ApiError && err.status >= 400 && err.status < 500) {
      toast.error("Couldn't save your answer", { id: `answer:${goalId}`, description: api.errorMessage(err) });
      void loadExercises(topologyId);
    }
    throw err;
  }
}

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
    useAppStore.getState().setExerciseDraft({ id, version: ex.version, value, opened: value, working: ex.working });
  } catch (err) {
    toast.error("Couldn't open the exercise", { description: api.errorMessage(err) });
  }
}

/** What was in the form when the user last wrote to the agent. Its draft builds on that;
 *  on anything typed since it doesn't. */
let agentKnows: ExerciseInput | null = null;
let agentWrote: ExerciseInput | null = null;
export const toldAgent = (value: ExerciseInput | null) => { agentKnows = value; };

/** Put the agent's draft into the form, unsaved like anything typed there. Unsaved work the
 *  agent didn't know of stays until the user says otherwise, and the rest can be had back. */
export async function takeAgentDraft(topologyId: string, id: string | null, exercise: Partial<ExerciseInput>, { replace = false } = {}): Promise<void> {
  const value = wholeExercise(exercise);
  let saved: ExerciseDetail | null = null;
  try {
    if (id) saved = await api.getExerciseDetail(id);
  } catch (err) {
    toast.error("Couldn't open the agent's draft", { description: api.errorMessage(err) });
    return;
  }
  const st = useAppStore.getState();
  if (st.backendId !== topologyId) return;
  const before = st.exerciseDraft;
  const unsaved = before && draftDirty(before) ? before : null;
  const holds = (known: ExerciseInput | null) => !!unsaved && !!known && same(unsaved.value, known);
  if (holds(value)) { openExercisesPanel(); return; }
  if (unsaved && !replace && !holds(agentKnows) && !holds(agentWrote)) {
    toast.info('The agent’s draft is ready', {
      description: 'What you were writing is still in the form.',
      duration: 20_000,
      action: { label: 'Show the draft', onClick: () => void takeAgentDraft(topologyId, id, exercise, { replace: true }) },
    });
    return;
  }
  st.setExerciseDraft({ id, version: saved?.version ?? 0, value, opened: saved ? inputOf(saved) : newExercise(), byAgent: true, working: saved?.working });
  st.setExercisesOpen(true);
  if (unsaved && !holds(agentWrote)) { // its own last draft, untouched, is in the chat
    toast.info('The agent’s draft replaced what was in the form', {
      duration: 20_000,
      action: { label: 'Put it back', onClick: () => { if (useAppStore.getState().backendId === topologyId) useAppStore.getState().setExerciseDraft(unsaved); } },
    });
  }
  agentWrote = value;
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
    saveFile(`${fileName(name)}-exercises.json`, toFile(name, all.map(inputOf)), 'application/json');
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
    const known = new Set(nodesOf(useAppStore.getState().topology).map((n) => n.id));
    const broken = found.filter((ex) => missesDevices(ex, known)).length;
    const added = `Added ${done} exercise${done === 1 ? '' : 's'}`;
    if (broken) {
      toast.warning(added, {
        description: `${broken === done ? (done === 1 ? 'It uses' : 'They use') : `${broken} of them ${broken === 1 ? 'uses' : 'use'}`} devices this topology doesn’t have. Edit ${broken === 1 ? 'it' : 'them'} and pick others before students start.`,
        duration: 12000,
      });
    } else toast.success(added);
  } catch (err) {
    toast.error("Couldn't import every exercise", { description: `${done} added. ${api.errorMessage(err)}` });
  }
  await loadExercises(topologyId);
}
