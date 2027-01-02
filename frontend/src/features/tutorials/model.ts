// Pure helpers over a tutorial and its per-session progress.
import type { TopologyData, Tutorial, TutorialCell, TutorialCommandCell } from '@/types/topology';

export type TutorialRuns = Record<string, number>;

export function commandCells(tutorial: Tutorial): TutorialCommandCell[] {
  return (tutorial.cells ?? []).filter((c): c is TutorialCommandCell => c.kind === 'command');
}

/** Commands run vs commands in the tutorial (cells deleted since don't count). */
export function progressOf(tutorial: Tutorial, runs: TutorialRuns | undefined): { run: number; total: number } {
  const cells = commandCells(tutorial);
  return { run: runs ? cells.filter((c) => runs[c.id] !== undefined).length : 0, total: cells.length };
}

/** The notes and commands a new version of these tutorials added or rewrote, by cell. */
export function rewritten(before: Tutorial[] = [], after: Tutorial[] = []): Record<string, 'new' | 'changed'> {
  const text = (c: TutorialCell) => (c.kind === 'markdown' ? c.source : [c.containerId, c.command, c.explanation ?? ''].join('\n'));
  const was = new Map(before.flatMap((t) => t.cells ?? []).map((c) => [c.id, text(c)]));
  return Object.fromEntries(after.flatMap((t) => t.cells ?? [])
    .filter((c) => was.get(c.id) !== text(c))
    .map((c) => [c.id, was.has(c.id) ? 'changed' : 'new']));
}

/** The step "Next" runs: the command after the one run most recently, or the
 *  first command when none has run. Null once the last one has run, and for good
 *  once all have: running one again doesn't unfinish the tutorial. */
export function nextCell(tutorial: Tutorial, runs: TutorialRuns | undefined): TutorialCommandCell | null {
  const cells = commandCells(tutorial);
  if (cells.every((c) => runs?.[c.id] !== undefined)) return null;
  let latest = -1;
  let latestAt = -Infinity;
  cells.forEach((c, i) => {
    const at = runs?.[c.id];
    if (at !== undefined && at >= latestAt) { latest = i; latestAt = at; }
  });
  return cells[latest + 1] ?? null;
}

/** The commands typed into a cell's terminal before it (the last 20), oldest
 *  first: an ssh or a REPL among them changes what the cell's command means. */
export function commandsBefore(tutorial: Tutorial, cell: TutorialCommandCell): string[] {
  const cells = commandCells(tutorial);
  return cells
    .slice(0, cells.findIndex((c) => c.id === cell.id))
    .filter((c) => c.containerId === cell.containerId && c.command.trim())
    .map((c) => c.command)
    .slice(-20);
}

/** What a step's command does: the saved text, else the one the tutor gave this
 *  student (while the command is still the one it explained). */
export function explanationOf(cell: TutorialCommandCell, asked: Record<string, { command: string; text: string }>): string | undefined {
  const theirs = asked[cell.id];
  return cell.explanation ?? (theirs?.command === cell.command ? theirs.text : undefined);
}

/** Whether a tutorial differs from the last save. Edits copy only what they
 *  touch (immer), so an unchanged tutorial is the very object that was saved. */
export function isTutorialUnsaved(tutorialId: string, topology: TopologyData, saved: TopologyData | null): boolean {
  const current = topology.tutorials?.find((t) => t.id === tutorialId);
  if (!saved) return !!current;
  return current !== saved.tutorials?.find((t) => t.id === tutorialId);
}
