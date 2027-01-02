import { useState } from 'react';
import { ClipboardCheck } from 'lucide-react';
import { useAppShallow } from '@/store/selectors';
import { Button } from '@/ui';
import { ProgressSheet } from './ProgressSheet';

/** A student's lab their instructor opened from the results: whose it is, what it
 *  doesn't bring back, and the way back to grading it. */
export function SubmissionBanner() {
  const { submission: of, deployStatus, saved } = useAppShallow((s) => ({ submission: s.submission, deployStatus: s.deployStatus, saved: !!s.savedState }));
  const [open, setOpen] = useState(false);
  if (!of) return null;
  // Destroyed without saving: a deploy would start from nothing.
  const gone = deployStatus === 'idle' && !saved;
  return (
    <div className="flex items-center gap-2 border-b border-border bg-info-soft px-3 py-1 text-xs text-info" role="status">
      <span className="min-w-0 flex-1">
        {gone
          ? `${of.username}’s lab was destroyed here without saving. Open it from the results again to get it back as they submitted it.`
          : `${of.username}’s lab as they submitted it${of.number > 1 ? ` (try ${of.number})` : ''}: their files and settings. Programs they had started, like a web server, aren’t running.`}
      </span>
      <Button size="xs" variant="ghost" onClick={() => setOpen(true)}><ClipboardCheck /> Back to results</Button>
      {open ? <ProgressSheet exercises={[{ id: of.exercise_id, title: of.title }]} student={of.user_id} onClose={() => setOpen(false)} /> : null}
    </div>
  );
}
