// What a student hears from their instructor: messages, a word on their work, a pause,
// that somebody stopped their lab, and that they asked for help. One poller for the whole app, running while a student is signed in; it also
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
const handsSeenKey = () => `ae3gis.class.hands.${useAppStore.getState().user?.id}`;

interface ClassNowStore extends api.ClassNow {
  /** The newest message this student closed: it and the ones before it are read. */
  seen: number;
  /** The same for their labs that somebody stopped: when the newest one went down. */
  stopsSeen: string;
  /** And for raised hands, to staff: when the newest one they know of went up. */
  handsSeen: string;
  /** "Show" on a notice about their work: the open exercise scrolls to what was said. */
  showing: { exerciseId: string; number: number } | null;
}

const QUIET: api.ClassNow = { paused_at: null, help_at: null, messages: [], stopped: [], feedback: [], hands: [], visits: [] };

export const useClassNow = create<ClassNowStore>()(() => ({ ...QUIET, seen: 0, stopsSeen: '', handsSeen: '', showing: null }));

function read(key: string): string {
  try { return localStorage.getItem(key) ?? ''; } catch { return ''; }
}

function remember(key: string, what: string): void {
  try { localStorage.setItem(key, what); } catch { /* shown again next time */ }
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
export function followClass(everyMs = POLL_MS): () => void {
  let timer: ReturnType<typeof setTimeout> | undefined;
  let over = false;
  useClassNow.setState({ seen: Number(read(seenKey())) || 0, stopsSeen: read(stopsSeenKey()), handsSeen: read(handsSeenKey()) });
  const next = async () => {
    clearTimeout(timer);
    await look();
    if (!over) timer = setTimeout(() => void next(), document.hidden ? HIDDEN_POLL_MS : everyMs);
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

/** The messages so far are read. */
export function messagesRead(): void {
  const { messages, seen: was } = useClassNow.getState();
  const seen = Math.max(was, ...messages.map((m) => m.id));
  remember(seenKey(), String(seen));
  useClassNow.setState({ seen });
}

/** They know that these labs were stopped. */
export function stopsRead(): void {
  const { stopped, stopsSeen: was } = useClassNow.getState();
  const stopsSeen = stopped[0]?.at ?? was;
  remember(stopsSeenKey(), stopsSeen);
  useClassNow.setState({ stopsSeen });
}

/** They know who asks for help so far. */
export function handsRead(): void {
  const { hands = [], handsSeen: was } = useClassNow.getState();
  const handsSeen = hands.reduce((newest, h) => (h.at > newest ? h.at : newest), was);
  remember(handsSeenKey(), handsSeen);
  useClassNow.setState({ handsSeen });
}

/** What was said about these tries is read. Quiet: a failure shows it again. */
export async function feedbackRead(items: api.Feedback[]): Promise<void> {
  for (const f of items) {
    useClassNow.setState((s) => ({ feedback: s.feedback.filter((x) => x !== f) }));
    try { take(await api.readFeedback(f)); } catch { /* it comes back with the next look */ }
  }
}

/** An exercise is on screen: so is what was said about it. */
export function feedbackSeen(exerciseId: string): void {
  void feedbackRead(useClassNow.getState().feedback.filter((f) => f.exercise_id === exerciseId));
}

export async function askForHelp(asking: boolean): Promise<void> {
  try {
    take(await api.askForHelp(asking));
  } catch (err) {
    toast.error("Couldn't reach your instructor", { description: api.errorMessage(err) });
  }
}
