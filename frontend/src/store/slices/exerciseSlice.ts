import type { ExerciseView } from '@/api/client';
import type { ExerciseSlice, SliceCreator } from '../types';

const skewOf = (view: ExerciseView | undefined) => (view ? Date.parse(view.now) - Date.now() : 0);

/** The Exercises section. It shares the right column with Tutorials and
 *  Datasets: opening one closes the others. */
export const createExerciseSlice: SliceCreator<ExerciseSlice> = (set) => ({
  exercisesOpen: false,
  exercises: [],
  exercisesFor: null,
  exerciseSkew: 0,
  activeExerciseId: null,
  exerciseDraft: null,

  setExercisesOpen: (open) =>
    set((s) => {
      s.exercisesOpen = open;
      if (open) {
        s.tutorialsOpen = false;
        s.datasetsOpen = false;
      }
    }, false, 'setExercisesOpen'),

  setExercises: (topologyId, exercises) =>
    set((s) => {
      s.exercises = exercises;
      s.exercisesFor = topologyId;
      if (exercises.length) s.exerciseSkew = skewOf(exercises[0]);
    }, false, 'setExercises'),

  putExercise: (topologyId, exercise) =>
    set((s) => {
      if (s.exercisesFor !== topologyId) return;
      const at = s.exercises.findIndex((e) => e.id === exercise.id);
      if (at === -1) s.exercises.push(exercise);
      else s.exercises[at] = exercise;
      s.exerciseSkew = skewOf(exercise);
    }, false, 'putExercise'),

  setActiveExercise: (activeExerciseId) => set({ activeExerciseId }, false, 'setActiveExercise'),

  setExerciseDraft: (exerciseDraft) => set({ exerciseDraft }, false, 'setExerciseDraft'),

  editExerciseDraft: (recipe) =>
    set((s) => {
      if (s.exerciseDraft) recipe(s.exerciseDraft.value);
    }, false, 'editExerciseDraft'),

  resetExerciseSession: () => set({ exercises: [], exercisesFor: null, activeExerciseId: null, exerciseDraft: null }, false, 'resetExerciseSession'),
});
