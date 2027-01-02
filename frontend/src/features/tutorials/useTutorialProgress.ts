// Which steps of a tutorial ran is known in this tab only. Two things need it longer:
// a student who closes the tab by accident goes on where they were, as long as it is
// the same lab (kept in this browser), and their instructor sees how far they are.
import { useEffect } from 'react';
import { followTutorial } from '@/api/client';
import { useIsStudent } from '@/lib/permissions';
import { useAppStore, type CellStatus } from '@/store';
import { useAppShallow } from '@/store/selectors';
import type { TopologyData } from '@/types/topology';
import { progressOf, type TutorialRuns } from './model';

const KEY = 'ae3gis.tutorials';
/** Topologies remembered; the one used longest ago goes first. */
const KEEP = 20;

type Progress = Record<string, TutorialRuns>;
type Statuses = Record<string, Record<string, CellStatus>>;
interface Kept { deployedAt: string; progress: Progress; ends?: Statuses; at: number }

/** How steps ended. One still running is left out: nobody will hear its end after a reload. */
const ended = (all: Statuses): Statuses =>
  Object.fromEntries(Object.entries(all).map(([id, cells]) => [id, Object.fromEntries(Object.entries(cells).filter(([, c]) => c.state === 'done'))]));

/** Which tutorials are open: this browser tab's own, for a reload. */
const OPEN_KEY = 'ae3gis.tutorials.open';
interface Open { topologyId: string; ids: string[]; active: string | null; shown: boolean }
function wasOpen(topologyId: string): Open | null {
  try {
    const open = JSON.parse(sessionStorage.getItem(OPEN_KEY) ?? 'null') as Open | null;
    return open?.topologyId === topologyId ? open : null;
  } catch { return null; }
}

function stored(): Record<string, Kept> {
  try { return (JSON.parse(localStorage.getItem(KEY) ?? '{}') as Record<string, Kept> | null) ?? {}; } catch { return {}; }
}

function keep(topologyId: string, deployedAt: string, progress: Progress, ends: Statuses): void {
  const all = { ...stored(), [topologyId]: { deployedAt, progress, ends, at: Date.now() } };
  const newest = Object.entries(all).sort(([, a], [, b]) => b.at - a.at).slice(0, KEEP);
  try { localStorage.setItem(KEY, JSON.stringify(Object.fromEntries(newest))); } catch { /* full or off: this tab still knows */ }
}

/** The step run last: its tutorial, and how far that is. */
function latest(topology: TopologyData, progress: Progress): { title: string; run: number; total: number } | null {
  const last = (id: string) => Math.max(0, ...Object.values(progress[id] ?? {}));
  const tutorial = (topology.tutorials ?? []).filter((t) => last(t.id)).sort((a, b) => last(b.id) - last(a.id))[0];
  return tutorial ? { title: tutorial.title || 'Tutorial', ...progressOf(tutorial, progress[tutorial.id]) } : null;
}

export function useTutorialProgress(): void {
  const { backendId, deployedAt, progress, statuses, openIds, active, shown } = useAppShallow((s) => ({
    backendId: s.backendId, deployedAt: s.deployedAt, progress: s.tutorialProgress, statuses: s.cellStatus,
    openIds: s.openTutorialIds, active: s.activeTutorialId, shown: s.tutorialsOpen,
  }));
  const student = useIsStudent();

  useEffect(() => {
    if (!backendId) return;
    const was = wasOpen(backendId);
    const st = useAppStore.getState();
    if (!was?.ids.length || st.openTutorialIds.length) return;
    const beside = st.exercisesOpen || st.datasetsOpen; // open already: they stay in front
    was.ids.forEach((id) => st.openTutorial(id));
    st.setActiveTutorial(was.active);
    if (!was.shown || beside) useAppStore.setState({ tutorialsOpen: false, exercisesOpen: st.exercisesOpen, datasetsOpen: st.datasetsOpen });
  }, [backendId]);

  useEffect(() => {
    if (!backendId) return;
    const open: Open = { topologyId: backendId, ids: openIds, active, shown };
    try { sessionStorage.setItem(OPEN_KEY, JSON.stringify(open)); } catch { /* off: a reload shows the list */ }
  }, [backendId, openIds, active, shown]);

  // Before the effect that keeps it, which would write an empty one over it.
  useEffect(() => {
    if (!backendId || !deployedAt) return;
    const was = stored()[backendId];
    const st = useAppStore.getState();
    if (was?.deployedAt === deployedAt && !Object.keys(st.tutorialProgress).length) st.setTutorialProgress(was.progress, was.ends);
  }, [backendId, deployedAt]);

  useEffect(() => {
    if (!backendId || !deployedAt || useAppStore.getState().tutorialProgress !== progress) return;
    if (Object.keys(progress).length || stored()[backendId]) keep(backendId, deployedAt, progress, ended(statuses));
  }, [backendId, deployedAt, progress, statuses]);

  const at = useAppStore((s) => (student ? JSON.stringify(latest(s.topology, s.tutorialProgress)) : 'null'));
  useEffect(() => {
    const now = JSON.parse(at) as ReturnType<typeof latest>;
    // Nothing waits for it: the next step tells again.
    if (now) followTutorial(now.title, now.run, now.total).catch(() => {});
  }, [at]);
}
