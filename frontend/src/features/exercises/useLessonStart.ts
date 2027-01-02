import { useEffect, useRef } from 'react';
import { useIsStudent } from '@/lib/permissions';
import { useAppStore } from '@/store';
import { useAppShallow } from '@/store/selectors';
import { openExercisesPanel } from './actions';
import { runningExercise } from './model';
import { useExerciseRole } from './useExercises';

/** Opening a topology shows what there is to do in it: the exercise whose clock is
 *  running, whoever it is, and for a student the lesson's tutorials or exercises.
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
    if (!works || s.tutorialsOpen || s.exercisesOpen || s.datasetsOpen) return;
    if (runningExercise(s.exercises)) openExercisesPanel();
    else if (!student) return;
    else if (s.topology.tutorials?.length) s.setTutorialsOpen(true);
    else if (s.exercises.length) openExercisesPanel();
  }, [backendId, loaded, works, student]);
}
