import { openDatasetsPanel } from '@/features/datasets/actions';
import { openExercisesPanel } from '@/features/exercises/actions';
import { openTutorialsPanel } from '@/features/tutorials/actions';
import { focusWhenShown } from '@/lib/focus';

const OPEN = { Tutorials: openTutorialsPanel, Exercises: openExercisesPanel, Datasets: openDatasetsPanel };

/** Open a section of the right column and put the keyboard in it. */
export function goToSection(name: keyof typeof OPEN): void {
  OPEN[name]();
  focusWhenShown(() => document.querySelector<HTMLElement>(`section[aria-label="${name}"]`));
}
