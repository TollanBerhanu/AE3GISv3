import { ChevronLeft, ClipboardCheck, Plus, X } from 'lucide-react';
import { useAppStore } from '@/store';
import { useAppShallow } from '@/store/selectors';
import { hasMod } from '@/lib/keyboard';
import { useCan } from '@/lib/permissions';
import { useLabPulse } from '@/features/pulse/useLabPulse';
import { IconButton } from '@/ui';
import { editExercise } from './actions';
import { ExerciseEditor } from './ExerciseEditor';
import { ExerciseHome } from './ExerciseHome';
import { ExerciseWork } from './ExerciseWork';
import { useExerciseRole } from './useExercises';

/** The Exercises section of the right column: the list, one exercise to work on,
 *  or (its author) the form it is written in. */
export function ExercisesSection({ onSave }: { onSave: () => void }) {
  const { exercises, activeId, writing, backendId } = useAppShallow((s) => ({
    exercises: s.exercises,
    activeId: s.activeExerciseId,
    writing: !!s.exerciseDraft,
    backendId: s.backendId,
  }));
  // While the panel is open the canvas shows the lab live, as with a tutorial.
  useLabPulse();
  const role = useExerciseRole();
  const author = useCan('authorExercises') && role.authors;
  const active = exercises.find((e) => e.id === activeId) ?? null;
  const st = () => useAppStore.getState();

  return (
    <section
      aria-label="Exercises"
      data-own-keys
      className="flex h-full min-h-0 min-w-0 flex-col bg-surface"
      // Plain keys here are for the panel, not the canvas (Delete, Enter, E…).
      onKeyDown={(e) => { if (!hasMod(e) && !e.altKey) e.stopPropagation(); }}
    >
      <div className="ae-panel-header flex h-9 shrink-0 items-center gap-1 border-b border-border px-1">
        {active && !writing ? (
          <IconButton label="All exercises" size="icon-xs" onClick={() => st().setActiveExercise(null)}><ChevronLeft /></IconButton>
        ) : (
          <ClipboardCheck className="ml-1.5 mr-0.5 size-3.5 shrink-0 text-fg-muted" aria-hidden />
        )}
        <span className="ae-panel-title min-w-0 flex-1 truncate text-xs font-semibold">{writing ? 'Writing an exercise' : 'Exercises'}</span>
        {author && backendId && !writing ? <IconButton label="New exercise" size="icon-xs" onClick={() => void editExercise(null)}><Plus /></IconButton> : null}
        <IconButton label="Close exercises" size="icon-xs" onClick={() => st().setExercisesOpen(false)}><X /></IconButton>
      </div>
      {writing ? <ExerciseEditor /> : active ? <ExerciseWork key={active.id} view={active} author={author} /> : <ExerciseHome author={author} onSave={onSave} />}
    </section>
  );
}
