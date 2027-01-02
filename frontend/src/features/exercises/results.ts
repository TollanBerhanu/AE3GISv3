// The class's results as a table to open in a spreadsheet.
import type { ExerciseProgress, ProgressGoal, ProgressTry } from '@/api/client';

/** Quoted where it has to be. A spreadsheet runs what starts like a formula, so that gets a quote mark in front. */
function cell(value: string | number): string {
  if (typeof value === 'number') return String(value);
  const text = /^[=+\-@\t\r]/.test(value) ? `'${value}` : value;
  return /[",\n\r]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text;
}

const pad = (n: number) => String(n).padStart(2, '0');
/** "2026-12-26 17:42", where the instructor is: spreadsheets read it as a date. */
function when(iso: string | null | undefined): string {
  if (!iso) return '';
  const d = new Date(iso);
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

const minutes = (seconds: number) => Math.round(seconds / 6) / 10;
const result = (g: ProgressGoal | undefined) => (!g ? '' : g.met ? 'met' : g.to_read ? 'to read' : 'not met');

/** A row per student and kept try (the first, and the latest if they started over), a column per goal. */
export function resultsCsv({ goals, students }: ExerciseProgress): string {
  const rows: (string | number)[][] = [
    ['Student', 'Try', 'Started', 'Submitted', 'Minutes', 'Minutes over', 'Goals met', 'Goals', ...goals.map((g, i) => `${i + 1}. ${g.title}`)],
  ];
  for (const s of students) {
    const tries = [s.first, s.latest].filter((t): t is ProgressTry => !!t);
    if (!tries.length) rows.push([s.username, 'not started', '', '', '', '', 0, goals.length, ...goals.map(() => '')]);
    for (const t of tries) {
      rows.push([
        s.username, t.number, when(t.started_at), t.submitted_at ? when(t.submitted_at) : 'still working',
        t.submitted_at && t.time_s != null ? minutes(t.time_s) : '', t.over_by_s ? minutes(t.over_by_s) : 0, t.met, t.total,
        ...goals.map((g) => result(t.goals.find((x) => x.id === g.id))),
      ]);
    }
  }
  // The mark at the start has Excel read it as UTF-8.
  return `\uFEFF${rows.map((r) => r.map(cell).join(',')).join('\r\n')}\r\n`;
}
