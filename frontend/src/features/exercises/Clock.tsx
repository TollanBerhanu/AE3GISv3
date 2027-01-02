import { Timer } from 'lucide-react';
import type { ExerciseView } from '@/api/client';
import { cn } from '@/lib/cn';
import { clock, span } from './model';
import { useTryClock } from './useTryClock';

/** "12:31", or "12:31 of 30:00" with a time limit; past it, how far over. */
export function TryTimer({ view, className }: { view: ExerciseView; className?: string }) {
  const t = useTryClock(view);
  if (!t) return null;
  const limit = view.time_limit_min ? view.time_limit_min * 60 : null;
  return (
    <span className={cn('flex items-center gap-1 font-mono text-xs tabular-nums', t.over ? 'text-warning' : 'text-fg-muted', className)} role="timer" aria-label={t.running ? 'Time so far' : 'Time taken'}>
      <Timer className="size-3.5 shrink-0" aria-hidden />
      {clock(t.elapsed)}
      {limit ? <span className="text-fg-subtle">/ {clock(limit)}</span> : null}
      {t.over ? <span className="font-sans">· {span(t.over)} over</span> : null}
    </span>
  );
}
