import { Button, Dialog } from '@/ui';

/** Asks before a password reset: it signs them out at once, wherever they are working. */
export function ResetPasswordDialog({ who, onCancel, onReset }: { who: string | null; onCancel: () => void; onReset: () => void }) {
  return (
    <Dialog
      open={who !== null}
      onOpenChange={(o) => !o && onCancel()}
      title={`Reset ${who ?? 'their'}’s password?`}
      size="sm"
      footer={
        <>
          <Button variant="ghost" onClick={onCancel}>Cancel</Button>
          <Button variant="primary" onClick={onReset}>Reset password</Button>
        </>
      }
    >
      <p className="text-xs text-fg-muted">Their old one stops working and they are signed out everywhere. You get a temporary password to give them. Their labs keep running.</p>
    </Dialog>
  );
}
