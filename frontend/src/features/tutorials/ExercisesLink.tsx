import { ChevronRight, ClipboardCheck } from 'lucide-react';
import { openExercisesPanel } from '@/features/exercises/actions';
import { cn } from '@/lib/cn';
import { useAppStore } from '@/store';

/** From the tutorials to the topology's exercises, when it has any. */
export function ExercisesLink({ className }: { className?: string }) {
  const count = useAppStore((s) => (s.exercisesFor === s.backendId ? s.exercises.length : 0));
  if (!count) return null;
  return (
    <button type="button" onClick={() => openExercisesPanel()} className={cn('flex w-full shrink-0 items-center gap-2 px-3 py-2 text-left text-xs text-fg-muted hover:bg-hover hover:text-fg', className)}>
      <ClipboardCheck className="size-3.5 shrink-0" aria-hidden /> {count === 1 ? 'There is an exercise too' : `There are ${count} exercises too`} <ChevronRight className="ml-auto size-3.5" aria-hidden />
    </button>
  );
}
