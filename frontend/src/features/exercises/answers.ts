// Answers that save by themselves, kept outside React: one typed just before the
// panel closes, the page reloads or the connection drops still gets there. A box
// shows the server's answer, except while it holds something newer.
import { useEffect } from 'react';
import { create } from 'zustand';
import * as api from '@/api/client';
import { sendAnswer } from './actions';

/** They stopped typing: save. */
const PAUSE_MS = 1000;
const RETRY_MS = 3000;

interface Written {
  topologyId: string;
  exerciseId: string;
  goalId: string;
  text: string;
  /** waiting: nobody answered, tried again by itself; failed: the server said no. */
  state: 'typing' | 'sending' | 'saved' | 'waiting' | 'failed';
  /** Nobody is in the box: once saved, it shows what the server has. */
  left: boolean;
}
export type AnswerState = Written['state'];

const useWritten = create<{ written: Record<string, Written> }>(() => ({ written: {} }));
const timers = new Map<string, ReturnType<typeof setTimeout>>();
const sending = new Map<string, Promise<void>>();

const keyOf = (topologyId: string, exerciseId: string, goalId = '') => `${topologyId}/${exerciseId}/${goalId}`;
const all = () => useWritten.getState().written;
const set = (key: string, w: Written) => useWritten.setState((s) => ({ written: { ...s.written, [key]: w } }));
const update = (key: string, over: Partial<Written>) => { if (all()[key]) set(key, { ...all()[key], ...over }); };
const drop = (key: string) => {
  clearTimeout(timers.get(key));
  useWritten.setState((s) => ({ written: Object.fromEntries(Object.entries(s.written).filter(([k]) => k !== key)) }));
};
const later = (key: string, ms: number) => {
  clearTimeout(timers.get(key));
  timers.set(key, setTimeout(() => void send(key), ms));
};

/** Saves until nothing newer is left behind. One request at a time, so the text
 *  written last is the one that is kept; `leaving` the page, one under way may
 *  not make it, so the text goes out once more. */
function send(key: string, leaving = false): Promise<void> {
  clearTimeout(timers.get(key));
  if (!leaving && sending.has(key)) return sending.get(key)!;
  const loop = (async () => {
    for (let w = all()[key]; w; w = all()[key]) {
      if (w.state === 'saved') {
        if (w.left) drop(key);
        return;
      }
      // While it is tried again, it goes on saying that it isn't saved.
      if (w.state !== 'waiting') update(key, { state: 'sending' });
      try {
        await sendAnswer(w.topologyId, w.exerciseId, w.goalId, w.text, leaving);
      } catch (err) {
        const retry = api.isUnreachable(err) || (err instanceof api.ApiError && err.status >= 500);
        update(key, { state: retry ? 'waiting' : 'failed' });
        if (retry) later(key, RETRY_MS);
        return;
      }
      const now = all()[key];
      if (now?.text === w.text) update(key, { state: 'saved' });
      else if (now && !now.left) { later(key, PAUSE_MS); return; } // still typing
    }
  })().finally(() => { if (sending.get(key) === loop) sending.delete(key); });
  sending.set(key, loop);
  return loop;
}

/** What they wrote so far: saved when they pause. */
export function writeAnswer(topologyId: string, exerciseId: string, goalId: string, text: string): void {
  const key = keyOf(topologyId, exerciseId, goalId);
  set(key, { topologyId, exerciseId, goalId, text, state: 'typing', left: false });
  later(key, PAUSE_MS);
}

/** They are done with it: save it now. */
export function leaveAnswer(topologyId: string, exerciseId: string, goalId: string): void {
  void finish(keyOf(topologyId, exerciseId, goalId));
}

function finish(key: string): Promise<void> {
  // One under way takes the newer text along: that is saving too.
  update(key, { left: true, ...(all()[key]?.state === 'typing' && sending.has(key) ? { state: 'sending' } : {}) });
  return send(key);
}

/** Save everything written in an exercise, before it is submitted. False: nobody
 *  answered, so something is still missing. */
export async function saveAnswers(topologyId: string, exerciseId: string): Promise<boolean> {
  const mine = () => Object.keys(all()).filter((k) => k.startsWith(keyOf(topologyId, exerciseId)));
  await Promise.all(mine().map(finish));
  return !mine().some((k) => all()[k].state === 'waiting');
}

/** Texts by key, kept in this browser tab, so that a reload leaves them too. */
function textsOf(name: string) {
  const all = (): Record<string, string> => {
    try { return JSON.parse(sessionStorage.getItem(name) ?? '{}') as Record<string, string>; } catch { return {}; }
  };
  const keep = (texts: Record<string, string>) => {
    try { sessionStorage.setItem(name, JSON.stringify(texts)); } catch { /* storage unavailable: a reload loses them */ }
  };
  return {
    get: (key: string): string | undefined => all()[key],
    has: (key: string): boolean => key in all(),
    set: (key: string, text: string) => keep({ ...all(), [key]: text }),
    delete: (key: string) => keep(Object.fromEntries(Object.entries(all()).filter(([k]) => k !== key))),
    /** Those whose key begins with it (nothing: all). */
    clear: (prefix = '') => keep(Object.fromEntries(Object.entries(all()).filter(([k]) => !k.startsWith(prefix)))),
  };
}

/** Comments an instructor has written but not saved yet, by try and goal: looking at
 *  another try or student leaves them where they are. */
export const unsavedComments = textsOf('ae3gis.comments');

/** Answers that go out with a button, and haven't. */
export const unsentAnswers = textsOf('ae3gis.answers');

/** A new try starts empty, and signing out leaves nothing behind (no exercise named: all of them). */
export function forgetAnswers(topologyId?: string, exerciseId?: string): void {
  const prefix = topologyId && exerciseId ? keyOf(topologyId, exerciseId) : '';
  if (!prefix) unsavedComments.clear();
  unsentAnswers.clear(prefix);
  for (const key of Object.keys(all())) if (key.startsWith(prefix)) drop(key);
}

/** What a box holds that the server may not, or null. */
export const useWrittenAnswer = (topologyId: string, exerciseId: string, goalId: string): Written | null =>
  useWritten((s) => s.written[keyOf(topologyId, exerciseId, goalId)] ?? null);

/** Save on the way out of the page and once back online, and have the browser
 *  ask before it drops an answer that can't be saved right now. */
export function useAnswersOnTheWayOut(): void {
  useEffect(() => {
    const flush = (leaving: boolean) => { for (const [key, w] of Object.entries(all())) if (w.state !== 'saved') void send(key, leaving); };
    const out = () => flush(true);
    const hidden = () => { if (document.visibilityState === 'hidden') flush(true); };
    const online = () => flush(false);
    const ask = (e: BeforeUnloadEvent) => { if (Object.values(all()).some((w) => w.state === 'waiting')) e.preventDefault(); };
    window.addEventListener('pagehide', out);
    document.addEventListener('visibilitychange', hidden);
    window.addEventListener('online', online);
    window.addEventListener('beforeunload', ask);
    return () => {
      window.removeEventListener('pagehide', out);
      document.removeEventListener('visibilitychange', hidden);
      window.removeEventListener('online', online);
      window.removeEventListener('beforeunload', ask);
    };
  }, []);
}
