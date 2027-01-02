// What a student hears from their instructor: messages, a pause, that somebody stopped
// their lab, and that they asked for help. One poller for the whole app, running while a student is signed in; it also
// is what tells the instructor that they are here. Its own small store: none of it is
// saved or undoable.
import { create } from 'zustand';
import * as api from '@/api/client';
import { useAppStore } from '@/store';
import { loadExercises } from '@/features/exercises/actions';
import { toast } from '@/ui';

const POLL_MS = 5000;
/** In a tab behind another: still here, and back at once when it is looked at. */
const HIDDEN_POLL_MS = 60_000;
/** Per user: a computer in a lab room has many. */
const seenKey = () => `ae3gis.class.seen.${useAppStore.getState().user?.id}`;
const stopsSeenKey = () => `ae3gis.class.stops.${useAppStore.getState().user?.id}`;

interface ClassNowStore extends api.ClassNow {
  /** The newest message this student closed: it and the ones before it are read. */
  seen: number;
  /** The same for their labs that somebody stopped: when the newest one went down. */
  stopsSeen: string;
}

const QUIET: api.ClassNow = { paused_at: null, help_at: null, messages: [], stopped: [] };

export const useClassNow = create<ClassNowStore>()(() => ({ ...QUIET, seen: 0, stopsSeen: '' }));

function read(key: string): string {
  try { return localStorage.getItem(key) ?? ''; } catch { return ''; }
}

function take(now: api.ClassNow): void {
  const was = useClassNow.getState().paused_at ?? null;
  useClassNow.setState(now);
  // The clocks of the open topology's exercises stop, or go on, with the class.
  const { backendId } = useAppStore.getState();
  if ((now.paused_at ?? null) !== was && backendId) void loadExercises(backendId);
}

async function look(): Promise<void> {
  try { take(await api.getClassNow()); } catch { /* the next look tells */ }
}

/** Listen to the class until the returned function is called. */
export function followClass(): () => void {
  let timer: ReturnType<typeof setTimeout> | undefined;
  let over = false;
  useClassNow.setState({ seen: Number(read(seenKey())) || 0, stopsSeen: read(stopsSeenKey()) });
  const next = async () => {
    clearTimeout(timer);
    await look();
    if (!over) timer = setTimeout(() => void next(), document.hidden ? HIDDEN_POLL_MS : POLL_MS);
  };
  const shown = () => { if (!document.hidden) void next(); };
  void next();
  document.addEventListener('visibilitychange', shown);
  return () => {
    over = true;
    clearTimeout(timer);
    document.removeEventListener('visibilitychange', shown);
    useClassNow.setState(QUIET);
  };
}

/** "Got it": everything so far is read. */
export function newsRead(): void {
  const was = useClassNow.getState();
  const seen = Math.max(was.seen, ...was.messages.map((m) => m.id));
  const stopsSeen = was.stopped[0]?.at ?? was.stopsSeen;
  try {
    localStorage.setItem(seenKey(), String(seen));
    localStorage.setItem(stopsSeenKey(), stopsSeen);
  } catch { /* shown again next time */ }
  useClassNow.setState({ seen, stopsSeen });
}

export async function askForHelp(asking: boolean): Promise<void> {
  try {
    take(await api.askForHelp(asking));
  } catch (err) {
    toast.error("Couldn't reach your instructor", { description: api.errorMessage(err) });
  }
}
