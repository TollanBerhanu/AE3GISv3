// The class's results as a table to open in a spreadsheet.
import type { ExerciseProgress, ProgressGoal } from '@/api/client';
import { forAll } from './model';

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
/** "not met": they tried. */
const result = (g: ProgressGoal | undefined) =>
  (!g ? '' : g.met ? 'met' : g.to_read ? 'to read' : g.tries || g.answer ? 'not met' : g.outcome === 'error' ? 'not checked' : 'not tried');

/** A row per student and try, a column per goal and per value that differs between students, and what was said. */
export function resultsCsv({ goals, students }: ExerciseProgress): string {
  const own = [...new Set(students.flatMap((s) => s.tries.flatMap((t) => Object.keys(t.values ?? {}))))];
  const rows: (string | number)[][] = [
    ['Student', 'Try', 'Started', 'Submitted', 'Minutes', 'Minutes over the limit', 'Goals met', 'Of', ...goals.map((g, i) => `${i + 1}. ${forAll(g.title)}`), ...own, 'Comments'],
  ];
  for (const s of students) {
    if (!s.tries.length) rows.push([s.username, 'not started', '', '', '', '', 0, goals.length, ...goals.map(() => ''), ...own.map(() => ''), '']);
    for (const t of s.tries) {
      rows.push([
        s.username, t.number, when(t.started_at), t.submitted_at ? when(t.submitted_at) : 'still working',
        t.submitted_at && t.time_s != null ? minutes(t.time_s) : '', t.over_by_s ? minutes(t.over_by_s) : 0, t.met, t.total,
        ...goals.map((g) => result(t.goals.find((x) => x.id === g.id))),
        ...own.map((name) => t.values?.[name] ?? ''),
        goals.flatMap((g, i) => { const said = t.goals.find((x) => x.id === g.id)?.comment; return said ? [`${i + 1}. ${said}`] : []; }).join('\n'),
      ]);
    }
  }
  // The mark at the start has Excel read it as UTF-8.
  return `\uFEFF${rows.map((r) => r.map(cell).join(',')).join('\r\n')}\r\n`;
}
