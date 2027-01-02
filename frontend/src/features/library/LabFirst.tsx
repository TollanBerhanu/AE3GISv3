import { Square } from 'lucide-react';
import type { TopologySummary } from '@/api/client';
import { Button } from '@/ui';
import { canDestroy } from './model';

/** In a dialog that deletes something whose lab still runs: that the lab goes first, and the way there. */
export function LabFirst({ t, lab, onDestroy }: {
  t: TopologySummary;
  /** "Its lab", "alice’s lab “Two routers”". */
  lab: string;
  onDestroy: (t: TopologySummary) => void;
}) {
  return (
    <div role="status" className="flex items-center gap-3 rounded-md bg-warning-soft px-3 py-2 text-xs text-warning">
      <span className="min-w-0 flex-1">
        {canDestroy(t)
          ? `${lab} is ${t.status === 'error' ? 'not cleaned up' : 'running'}. Destroy it first.`
          : `${lab} is ${t.status === 'destroying' ? 'being destroyed' : 'starting'}. Wait until that is done.`}
      </span>
      {canDestroy(t) ? <Button size="xs" variant="secondary" onClick={() => onDestroy(t)}><Square /> Destroy lab…</Button> : null}
    </div>
  );
}
