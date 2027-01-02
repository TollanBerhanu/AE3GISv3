import { useState } from 'react';
import { BookText } from 'lucide-react';
import type { PresetSummary } from '@/api/client';
import { cn } from '@/lib/cn';
import { Button } from '@/ui';
import { WhatsInside } from './TopologyCard';
import { CardGrid } from './TopologyCollection';

/** Templates: each one makes a new topology of the caller's. */
export function PresetsSection({ presets, busyId, onUse, empty }: {
  presets: PresetSummary[];
  busyId: string | null;
  onUse: (id: string) => void;
  empty: React.ReactNode;
}) {
  if (presets.length === 0) return <>{empty}</>;
  return (
    <CardGrid>
      {presets.map((p) => (
        <li key={p.id} className="flex flex-col gap-2 rounded-xl border border-border bg-surface p-4 shadow-sm">
          <div className="text-sm font-medium">{p.name}</div>
          <Description text={p.description} />
          <div className="mt-auto flex items-center justify-between pt-1 text-2xs text-fg-subtle">
            <span className="flex min-w-0 items-center gap-2.5">
              <WhatsInside t={{ tutorials: p.tutorial_count, exercises: p.exercise_count }} />
              {p.guide_url ? (
                <a href={p.guide_url} target="_blank" rel="noreferrer" title="How to run it in class (opens GitHub)" className="flex shrink-0 items-center gap-1 text-accent hover:underline">
                  <BookText className="size-3" aria-hidden /> Guide
                </a>
              ) : null}
            </span>
            <Button size="sm" onClick={() => onUse(p.id)} loading={busyId === p.id} disabled={busyId !== null}>Use preset</Button>
          </div>
        </li>
      ))}
    </CardGrid>
  );
}

/** Three lines; a longer one opens with a click. */
function Description({ text }: { text: string }) {
  const [open, setOpen] = useState(false);
  const [cut, setCut] = useState(false);
  return (
    <div className="text-xs text-fg-muted">
      <p ref={(el) => { if (el && !open) setCut(el.scrollHeight > el.clientHeight + 1); }} className={cn(!open && 'line-clamp-3')}>{text}</p>
      {cut ? <button type="button" aria-expanded={open} onClick={() => setOpen(!open)} className="mt-0.5 text-2xs text-accent hover:underline">{open ? 'Show less' : 'Show more'}</button> : null}
    </div>
  );
}
