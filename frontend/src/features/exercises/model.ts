// Exercises, the pure part: clocks, a try's state in words, and an exercise
// being written (its defaults, what is missing, what is sent).
import type { ExerciseDetail, ExerciseGoal, ExerciseInput, ExerciseTraffic, ExerciseView, GoalCheck, GoalView, ProgressTry, StudentProgress } from '@/api/client';
import type { ExerciseDraft } from '@/store/types';
import { generateId } from '@/lib/ids';

// ── time ──

/** "4:07", "1:04:07": a running clock. */
export function clock(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds));
  const pad = (n: number) => String(n).padStart(2, '0');
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  return h ? `${h}:${pad(m)}:${pad(s % 60)}` : `${m}:${pad(s % 60)}`;
}

/** "40 s", "12 min", "1 h 5 min": how long something took. */
export function span(seconds: number): string {
  if (seconds < 60) return `${Math.round(seconds)} s`;
  const min = Math.round(seconds / 60);
  if (min < 60) return `${min} min`;
  const h = Math.floor(min / 60);
  return min % 60 ? `${h} h ${min % 60} min` : `${h} h`;
}

export interface TryClock { running: boolean; elapsed: number; over: number }

/** A try's clock at `now` (ms on the server's clock); null before the start. It stands
 *  still while the instructor has paused the class, and a pause never counts. */
export function tryClock(view: ExerciseView, now: number): TryClock | null {
  const t = view.current_try;
  if (!t) return null;
  const stopped = t.submitted_at ?? t.paused_at;
  const end = stopped ? Date.parse(stopped) : now;
  const elapsed = Math.max(0, (end - Date.parse(t.started_at)) / 1000 - (t.paused_s ?? 0));
  return {
    running: !t.submitted_at,
    elapsed,
    over: t.submitted_at ? t.over_by_s ?? 0 : view.time_limit_min ? Math.max(0, elapsed - view.time_limit_min * 60) : 0,
  };
}

// ── a try ──

export type Phase = 'new' | 'running' | 'submitted';
export const phaseOf = (view: ExerciseView): Phase => (!view.current_try ? 'new' : view.current_try.submitted_at ? 'submitted' : 'running');
export const metCount = (goals: GoalView[]) => goals.filter((g) => g.met).length;

/** Nothing says yet whether a goal is met: this exercise shows its results at Submit. */
export const isSealed = (view: ExerciseView) => !!view.results_at_submit && phaseOf(view) !== 'submitted';

/** Written answers only their instructor can judge, and hasn't yet (`read`: somebody does). */
export const waitingCount = (view: ExerciseView, read: boolean) =>
  (read ? view.goals.filter((g) => g.kind === 'written' && g.answer && !g.met && !g.reviewed).length : 0);

/** A try in a few words: "2 of 4 goals met, 1 for your instructor to read", or before the
 *  results show, "1 of 3 questions answered" (null: it has no questions, so there is nothing to count). */
export function countOf(view: ExerciseView, read = false): { done: number; of: number; says: string } | null {
  if (!isSealed(view)) {
    const done = metCount(view.goals);
    const waiting = waitingCount(view, read);
    return { done, of: view.goals.length, says: `${done} of ${view.goals.length} goals met${waiting ? `, ${waiting} for your instructor to read` : ''}` };
  }
  const questions = view.goals.filter((g) => g.kind !== 'check');
  const done = questions.filter((g) => g.answer).length;
  return questions.length ? { done, of: questions.length, says: `${done} of ${questions.length} question${questions.length === 1 ? '' : 's'} answered` } : null;
}

/** What Submit looks at in the lab, and what stands in its way. `sealed`: nobody
 *  knows yet what is met, so only questions without an answer count. */
export function atSubmit(goals: GoalView[], sealed = false) {
  if (sealed) {
    const lab = goals.filter((g) => g.kind === 'check');
    return { unmet: goals.filter((g) => g.kind !== 'check' && !g.answer), lost: [], unseen: lab.filter((g) => g.outcome === 'error'), held: lab };
  }
  return {
    unmet: goals.filter((g) => !g.met && !g.lost && !(g.kind === 'written' && g.answer)),
    lost: goals.filter((g) => g.lost),
    /** Met, but nobody could look at them again. */
    unseen: goals.filter((g) => g.met && g.outcome === 'error'),
    /** Met, and to be checked again. */
    held: goals.filter((g) => g.hold && g.met),
  };
}

/** What is new from their instructor: "2/g1" for the first goal of the second try. */
export function newsOf(view: ExerciseView): string[] {
  const tries = [{ number: view.current_try?.number ?? 0, goals: view.goals }, ...(view.earlier ?? [])];
  return tries.flatMap((t) => t.goals.filter((g) => g.new).map((g) => `${t.number}/${g.id}`));
}

/** The exercise a student is working on that pauses their tutor, if one does. */
export function pausesTutor(exercises: ExerciseView[]): ExerciseView | null {
  return exercises.find((e) => phaseOf(e) === 'running' && !e.tutor_allowed) ?? null;
}

/** The one whose clock the top bar shows. */
export const runningExercise = (exercises: ExerciseView[]) => exercises.find((e) => phaseOf(e) === 'running') ?? null;

// ── the class ──

/** The try a student's row shows: the first (it is the one that says what they
 *  could do); starting over is practice. */
export const shownTry = (s: StudentProgress, latest: boolean): ProgressTry | null => s.tries.at(latest ? -1 : 0) ?? null;
export const toRead = (t: ProgressTry | null) => (t ? t.goals.filter((g) => g.to_read).length : 0);
/** Answers waiting for the instructor in any of a student's tries. */
export const unread = (s: StudentProgress) => s.tries.reduce((n, t) => n + toRead(t), 0);

// ── writing one ──

/** Whether it names devices a topology doesn't have (one imported from another). */
export function missesDevices(ex: ExerciseInput, known: { has(id: string): boolean }): boolean {
  const used = [
    ...ex.goals.flatMap((g) => [...(g.check ? [g.check.node, ...(g.check.type === 'reach' ? [g.check.to] : [])] : []), ...(g.solution ?? []).map((s) => s.node)]),
    ...(ex.setup?.steps ?? []).map((s) => s.node),
    ...(ex.setup?.traffic ?? []).flatMap((t) => [...t.senders, ...t.receivers]),
  ];
  return used.some((id) => id && !known.has(id));
}

/** How a goal is met: one of the lab checks, or a question. */
export type Way = 'reach' | 'blocked' | 'command' | 'answer' | 'choice' | 'written';

export function wayOf(goal: ExerciseGoal): Way {
  if (goal.kind !== 'check') return goal.kind;
  return goal.check?.type === 'command' ? 'command' : goal.check?.blocked ? 'blocked' : 'reach';
}

/** The goal met another way. What was filled in stays where it still fits, and
 *  comes back when the choice does; `cleaned` drops the rest. */
export function withWay(goal: ExerciseGoal, way: Way): ExerciseGoal {
  if (way === 'choice') return { ...goal, kind: way, choices: goal.choices?.length ? goal.choices : ['', ''] };
  if (way === 'answer' || way === 'written') return { ...goal, kind: way };
  const check = goal.check ?? newCheck();
  if (way === 'command') return { ...goal, kind: 'check', check: check.type === 'command' ? check : { type: 'command', node: check.node, command: '', contains: '' } };
  const blocked = way === 'blocked';
  return { ...goal, kind: 'check', check: check.type === 'reach' ? { ...check, blocked } : { type: 'reach', node: check.node, to: '', port: null, blocked } };
}

export const newCheck = (): GoalCheck => ({ type: 'reach', node: '', to: '', port: null, blocked: false });

export function newGoal(): ExerciseGoal {
  return { id: generateId('goal'), title: '', kind: 'check', check: newCheck(), hold: false, answers: [], choices: [], hint: '', explanation: '', solution: [] };
}

export function newExercise(): ExerciseInput {
  return { title: '', instructions: '', goals: [newGoal()], setup: { steps: [], traffic: [] }, time_limit_min: null, tutor_allowed: false, results_at_submit: false };
}

export function inputOf(ex: ExerciseDetail): ExerciseInput {
  return {
    title: ex.title,
    instructions: ex.instructions ?? '',
    goals: ex.goals,
    setup: { steps: ex.setup?.steps ?? [], traffic: ex.setup?.traffic ?? [] },
    time_limit_min: ex.time_limit_min ?? null,
    tutor_allowed: ex.tutor_allowed ?? false,
    results_at_submit: ex.results_at_submit ?? false,
  };
}

/** One the agent wrote (it may leave out what it doesn't use), whole for the form. */
export function wholeExercise(ex: Partial<ExerciseInput>): ExerciseInput {
  return {
    ...newExercise(),
    ...ex,
    goals: (ex.goals ?? []).map((g) => ({ ...newGoal(), check: null, ...g })),
    setup: { steps: ex.setup?.steps ?? [], traffic: ex.setup?.traffic ?? [] },
  };
}

export const same = (a: ExerciseInput, b: ExerciseInput) => JSON.stringify(cleaned(a)) === JSON.stringify(cleaned(b));
export const draftDirty = (draft: ExerciseDraft | null) => !!draft && !same(draft.value, draft.opened);

const squeezed = (text: string) => text.split(/\s+/).filter(Boolean).join(' ');
/** The choices written so far, and which of them are right. */
export function choicesOf(goal: ExerciseGoal): { choices: string[]; right: string[] } {
  const choices = (goal.choices ?? []).map(squeezed).filter(Boolean);
  const right = new Set((goal.answers ?? []).map(squeezed));
  return { choices, right: choices.filter((c) => right.has(c)) };
}

/** What is sent: rows left empty go, and a goal keeps only what its kind has. */
export function cleaned(ex: ExerciseInput): ExerciseInput {
  return {
    ...ex,
    title: ex.title.trim(),
    goals: ex.goals.map((g) => ({
      ...g,
      title: g.title.trim(),
      check: g.kind === 'check' ? g.check ?? newCheck() : null,
      hold: g.kind === 'check' && !!g.hold,
      answers: g.kind === 'answer' ? (g.answers ?? []).map((a) => a.trim()).filter(Boolean) : g.kind === 'choice' ? choicesOf(g).right : [],
      choices: g.kind === 'choice' ? choicesOf(g).choices : [],
      solution: (g.solution ?? []).filter((s) => s.command.trim()),
    })),
    setup: { steps: (ex.setup?.steps ?? []).filter((s) => s.command.trim()), traffic: ex.setup?.traffic ?? [] },
  };
}

type Known = { has(id: string): boolean };
const nodeProblem = (id: string | undefined, nodes: Known) => (!id ? 'Pick a device' : nodes.has(id) ? null : 'That device is gone: pick another');

/** Why a check can't run as written, or null. */
export function checkProblem(check: GoalCheck | null | undefined, nodes: Known): string | null {
  if (!check) return 'Say what to check';
  const node = nodeProblem(check.node, nodes);
  if (node) return node;
  if (check.type === 'command') return check.command.trim() ? null : 'Write the command to run';
  return nodeProblem(check.to, nodes) ?? (check.to === check.node ? 'Pick two different devices' : null);
}

const stepsProblem = (steps: { node: string; command: string }[] | undefined, nodes: Known) =>
  (steps ?? []).filter((s) => s.command.trim()).map((s) => nodeProblem(s.node, nodes)).find(Boolean) ?? null;

/** What keeps a goal from being saved, or null. */
export function goalProblem(goal: ExerciseGoal, nodes: Known): string | null {
  if (!goal.title.trim()) return 'Say what the student should reach';
  if (goal.kind === 'check') {
    const problem = checkProblem(goal.check, nodes);
    if (problem) return problem;
  }
  if (goal.kind === 'answer' && !(goal.answers ?? []).some((a) => a.trim())) return 'Give at least one accepted answer';
  if (goal.kind === 'choice') {
    const { choices, right } = choicesOf(goal);
    if (choices.length < 2) return 'Give at least two choices';
    if (new Set(choices.map((c) => c.toLowerCase())).size < choices.length) return 'Two choices are the same';
    if (!right.length) return 'Tick the right choice';
  }
  const solution = stepsProblem(goal.solution, nodes);
  return solution ? `Solution: ${solution.toLowerCase()}` : null;
}

const trafficProblem = (t: ExerciseTraffic, nodes: Known) => {
  const from = t.senders.filter((id) => nodes.has(id));
  const to = t.receivers.filter((id) => nodes.has(id));
  if (!from.length) return 'Pick who sends';
  if (!to.length) return 'Pick who is asked';
  return from.length === 1 && to.length === 1 && from[0] === to[0] ? 'A device does not ask itself' : null;
};

/** The options an exercise has set, in a few words. */
export function optionsSet(ex: ExerciseInput): string {
  const lab = (ex.setup?.steps ?? []).length + (ex.setup?.traffic ?? []).length;
  return [ex.time_limit_min ? `${ex.time_limit_min} min` : '', ex.tutor_allowed ? 'tutor on' : '', ex.results_at_submit ? 'results after Submit' : '', lab ? 'prepares the lab' : ''].filter(Boolean).join(' · ');
}

export interface Problems {
  title: string | null;
  goals: Record<string, string>;
  setup: string | null;
}

/** Everything that keeps an exercise from being saved; null when nothing does. */
export function problemsOf(ex: ExerciseInput, nodes: Known): Problems | null {
  const goals: Record<string, string> = {};
  for (const g of ex.goals) {
    const problem = goalProblem(g, nodes);
    if (problem) goals[g.id] = problem;
  }
  const out: Problems = {
    title: ex.title.trim() ? null : 'Give the exercise a title',
    goals,
    setup: stepsProblem(ex.setup?.steps, nodes) ?? (ex.setup?.traffic ?? []).map((t) => trafficProblem(t, nodes)).find(Boolean) ?? null,
  };
  return out.title || out.setup || Object.keys(goals).length ? out : null;
}

// ── a file of them ──

const FORMAT = 'ae3gis-exercises';

export function toFile(topology: string, exercises: ExerciseInput[]): string {
  return JSON.stringify({ format: FORMAT, topology, exercises }, null, 2);
}

/** The exercises in such a file; throws in words when it isn't one. */
export function fromFile(text: string): ExerciseInput[] {
  let parsed: unknown;
  try { parsed = JSON.parse(text); } catch { throw new Error('That file is not JSON.'); }
  const file = parsed as { format?: string; exercises?: ExerciseInput[] } | null;
  if (file?.format !== FORMAT || !Array.isArray(file.exercises)) throw new Error('That file holds no exercises. Export them from an Exercises panel.');
  return file.exercises;
}
