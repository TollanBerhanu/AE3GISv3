import { ClipboardCheck } from 'lucide-react';
import { useAppStore } from '@/store';
import { Button, IconButton } from '@/ui';
import { clock, runningExercise } from './model';
import { useTryClock } from './useTryClock';

/** In the top bar while the topology has exercises: opens them, and shows the clock
 *  of the one in progress whatever else is on screen. */
export function ExercisesButton() {
  const exercises = useAppStore((s) => s.exercises);
  const open = useAppStore((s) => s.exercisesOpen);
  const running = runningExercise(exercises);
  const t = useTryClock(running);
  if (!exercises.length) return null;
  const toggle = () => {
    const st = useAppStore.getState();
    if (!open && running) st.setActiveExercise(running.id);
    st.setExercisesOpen(!open);
  };
  if (!running || !t) {
    return <IconButton label={open ? 'Hide exercises' : 'Exercises'} size="icon-sm" variant={open ? 'secondary' : 'ghost'} onClick={toggle}><ClipboardCheck /></IconButton>;
  }
  return (
    <Button size="sm" variant={open ? 'secondary' : 'ghost'} onClick={toggle} title={running.title} aria-label={`Exercise in progress: ${running.title}`}>
      <ClipboardCheck /> <span className={t.over ? 'font-mono tabular-nums text-warning' : 'font-mono tabular-nums'}>{clock(t.elapsed)}</span>
    </Button>
  );
}
