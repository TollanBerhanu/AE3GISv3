// Keeps the open topology's exercises current: loaded with it, again when its lab
// is deployed (a setup may be due), and now and then while the panel is open, so
// a student sees their instructor's comments and edits. Coming back to the window
// looks again: they may have gone on in another one.
import { useEffect } from 'react';
import { useAppShallow } from '@/store/selectors';
import { loadExercises } from './actions';
import { useAnswersOnTheWayOut } from './answers';

const REFRESH_MS = 20_000;

export function useExercises(): void {
  const { backendId, deployedAt, deployed, open } = useAppShallow((s) => ({
    backendId: s.backendId,
    deployedAt: s.deployedAt,
    deployed: s.deployStatus === 'deployed',
    open: s.exercisesOpen,
  }));
  useEffect(() => {
    if (!backendId) return;
    const load = () => void loadExercises(backendId);
    load();
    window.addEventListener('focus', load);
    const timer = open ? setInterval(load, REFRESH_MS) : undefined;
    return () => {
      window.removeEventListener('focus', load);
      clearInterval(timer);
    };
  }, [backendId, deployedAt, deployed, open]);
  useAnswersOnTheWayOut();
}

/** Whether the caller works on the open topology's exercises (its owner), only
 *  reads them (staff on a student's copy), and may write them. */
export function useExerciseRole(): { works: boolean; owner: string | null; authors: boolean } {
  return useAppShallow((s) => {
    const works = !s.authRequired || !s.user || !s.owner || s.owner.id === s.user.id;
    return {
      works,
      owner: works ? null : s.owner?.username ?? null,
      authors: !s.sourceId && s.owner?.role !== 'student' && s.user?.role !== 'student',
    };
  });
}
