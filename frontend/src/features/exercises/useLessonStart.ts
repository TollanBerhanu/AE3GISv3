import { useEffect, useRef } from 'react';
import { useIsStudent } from '@/lib/permissions';
import { useAppStore } from '@/store';
import { useAppShallow } from '@/store/selectors';
import { openExercisesPanel } from './actions';
import { newsOf, runningExercise } from './model';
import { useExerciseRole } from './useExercises';

/** Opening a topology shows what there is to do in it: the exercise whose clock is
 *  running, whoever it is, and for a student the one their instructor said something
 *  about, else the lesson's tutorials, or its exercises once they handed one in.
 *  Once per opening: closed, it stays closed. */
export function useLessonStart(): void {
  const { backendId, loaded } = useAppShallow((s) => ({ backendId: s.backendId, loaded: s.backendId !== null && s.exercisesFor === s.backendId }));
  const { works } = useExerciseRole();
  const student = useIsStudent();
  const shown = useRef<string | null>(null);
  useEffect(() => {
    if (!loaded || shown.current === backendId) return;
    shown.current = backendId;
    const s = useAppStore.getState();
    if (!works || s.exercisesOpen || s.datasetsOpen) return;
    const news = s.exercises.find((e) => newsOf(e).length);
    // Open from before a reload (`useTutorialProgress`): only what is new comes before it.
    if (s.tutorialsOpen) {
      if (student && news) openExercisesPanel(news.id);
      return;
    }
    const tried = s.exercises.find((e) => e.current_try);
    if (runningExercise(s.exercises)) openExercisesPanel();
    else if (!student) return;
    else if (news) openExercisesPanel(news.id);
    else if (s.topology.tutorials?.length && !tried) s.setTutorialsOpen(true);
    else if (s.exercises.length) openExercisesPanel(s.exercises.length === 1 ? tried?.id : undefined);
  }, [backendId, loaded, works, student]);
}
