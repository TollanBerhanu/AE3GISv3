import { useSyncExternalStore } from 'react';
import type { ExerciseView } from '@/api/client';
import { useAppStore } from '@/store';
import { tryClock, type TryClock } from './model';

// One tick for every clock on screen, so the top bar's and the panel's agree.
let now = Date.now();
let timer: ReturnType<typeof setInterval> | undefined;
const watchers = new Set<() => void>();
const tick = () => {
  now = Date.now();
  watchers.forEach((w) => w());
};

function watch(changed: () => void) {
  watchers.add(changed);
  if (watchers.size === 1) {
    now = Date.now();
    timer = setInterval(tick, 1000);
  }
  return () => {
    watchers.delete(changed);
    if (!watchers.size) clearInterval(timer);
  };
}
const idle = () => () => {};

/** A try's clock, ticking once a second while it runs, on the server's time. */
export function useTryClock(view: ExerciseView | null): TryClock | null {
  const skew = useAppStore((s) => s.exerciseSkew);
  const running = !!view?.current_try && !view.current_try.submitted_at;
  const at = useSyncExternalStore(running ? watch : idle, () => now);
  return view ? tryClock(view, at + skew) : null;
}
