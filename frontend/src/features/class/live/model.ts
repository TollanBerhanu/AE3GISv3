// The live class, as the instructor reads it: who needs them first, and what each
// student is at (pure).
import type { LiveClass, LiveStudent } from '@/api/client';

type Kind = NonNullable<LiveStudent['attention']>['kind'];

/** The most urgent first: a raised hand, then what stops somebody, then what may. */
const URGENCY: Kind[] = ['help', 'lab', 'check', 'tries', 'time', 'quiet', 'away'];

const rank = (s: LiveStudent) => (s.attention ? URGENCY.indexOf(s.attention.kind) : s.here ? URGENCY.length : URGENCY.length + 1);

/** Who may need the instructor on top, then who is here, then the rest; by name within
 *  each, so that rows only move when something changed. */
export function byNeed(students: LiveStudent[]): LiveStudent[] {
  return [...students].sort((a, b) => rank(a) - rank(b) || a.username.localeCompare(b.username));
}

export const TONE: Record<Kind, 'accent' | 'danger' | 'warning' | 'neutral'> = {
  help: 'accent', lab: 'danger', check: 'danger', tries: 'warning', time: 'warning', quiet: 'neutral', away: 'neutral',
};

/** "12 of 20 here · 3 may need you · 5 handed in today": earlier work is in the results. */
export function inShort(students: LiveStudent[]): string {
  const here = students.filter((s) => s.here).length;
  const need = students.filter((s) => s.attention && s.attention.kind !== 'away').length;
  const done = students.filter((s) => s.exercise?.submitted_at).length;
  return [
    `${here} of ${students.length} here`,
    need ? `${need} may need you` : null,
    done ? `${done} handed in today` : null,
  ].filter(Boolean).join(' · ');
}

export type Doing =
  | { kind: 'exercise'; exercise: NonNullable<LiveStudent['exercise']> }
  | { kind: 'tutorial'; tutorial: NonNullable<LiveStudent['tutorial']> }
  | null;

/** What a student did something in last: an exercise or a tutorial. */
export function doing(s: LiveStudent, now: string): Doing {
  const { exercise, tutorial } = s;
  if (!exercise) return tutorial ? { kind: 'tutorial', tutorial } : null;
  const moved = Date.parse(now) - exercise.quiet_s * 1000;
  return tutorial && Date.parse(tutorial.at) > moved ? { kind: 'tutorial', tutorial } : { kind: 'exercise', exercise };
}

/** "12 min", with a limit "12 of 30 min". */
export function onTheClock(e: { elapsed_s: number; time_limit_min?: number | null }): string {
  const min = Math.floor(e.elapsed_s / 60);
  return e.time_limit_min ? `${min} of ${e.time_limit_min} min` : `${min} min`;
}

export const labsUp = (data: LiveClass) => data.students.filter((s) => s.lab && s.lab.status !== 'destroying').length;
