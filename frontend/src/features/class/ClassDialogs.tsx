import type { TopologySummary } from '@/api/client';
import { LabFirst } from '@/features/library/LabFirst';
import type { StudentRow } from '@/features/library/model';
import { Button, Dialog } from '@/ui';
import { ResetPasswordDialog } from './ResetPasswordDialog';
import { TemporaryPasswordDialog } from './TemporaryPasswordDialog';
import type { ClassState } from './useClass';

/** Confirm removing a student or resetting their password; show a new password once. */
export function ClassDialogs({ cls, rows, onDestroyLab }: {
  cls: ClassState;
  /** The students as they are now: whose lab runs. */
  rows: StudentRow[];
  onDestroyLab: (t: TopologySummary) => void;
}) {
  const { pending, setPending } = cls;
  const leaving = pending?.kind === 'remove' ? pending.student : null;
  const row = rows.find((r) => r.id === leaving?.id);
  const labs = row?.running ?? [];
  return (
    <>
      <Dialog
        open={!!leaving}
        onOpenChange={(o) => !o && setPending(null)}
        title={`Remove ${leaving?.username ?? ''}?`}
        size="sm"
        footer={leaving ? (
          <>
            <Button variant="ghost" onClick={() => setPending(null)}>Cancel</Button>
            <Button variant="danger" disabled={labs.length > 0} onClick={() => cls.remove(leaving)}>Remove</Button>
          </>
        ) : null}
      >
        <div className="flex flex-col gap-3 text-xs text-fg-muted">
          <p>
            Their account and all their topologies are deleted for good
            {row?.submitted ? `, and so is their work on the ${row.submitted === 1 ? 'exercise' : `${row.submitted} exercises`} they handed in` : ''}.
          </p>
          {labs.map((t) => <LabFirst key={t.id} t={t} lab={`Their lab “${t.name}”`} onDestroy={onDestroyLab} />)}
        </div>
      </Dialog>

      <ResetPasswordDialog
        who={pending?.kind === 'reset' ? pending.student.username : null}
        onCancel={() => setPending(null)}
        onReset={() => { if (pending?.kind === 'reset') cls.resetPassword(pending.student); }}
      />
      <TemporaryPasswordDialog
        open={pending?.kind === 'password'}
        who={pending?.kind === 'password' ? `${pending.student}: they were signed out everywhere` : undefined}
        password={pending?.kind === 'password' ? pending.password : undefined}
        onClose={() => setPending(null)}
      />
    </>
  );
}
