import { useRef } from 'react';
import { Copy } from 'lucide-react';
import { Button, Dialog, toast } from '@/ui';

/** A temporary password, shown once: for a reset, or a new staff account. Only Done
 *  closes it: nobody can show this password again. */
export function TemporaryPasswordDialog({ open, title = 'Temporary password', who, password, onClose }: {
  open: boolean;
  title?: string;
  /** The account's username. */
  who: string | undefined;
  password: string | undefined;
  onClose: () => void;
}) {
  const code = useRef<HTMLElement>(null);

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(password ?? '');
    } catch {
      // A page served over plain http has no clipboard: copy it as a selection.
      if (code.current) window.getSelection()?.selectAllChildren(code.current);
      if (!document.execCommand?.('copy')) {
        toast.info('Your browser would not copy it', { description: 'It is selected: copy it with the keyboard.' });
        return;
      }
    }
    toast.success('Temporary password copied');
  };

  return (
    <Dialog
      open={open}
      onOpenChange={(o) => !o && onClose()}
      onEscapeKeyDown={(e) => e.preventDefault()}
      onInteractOutside={(e) => e.preventDefault()}
      hideClose
      title={title}
      description={who ? `For ${who}.` : undefined}
      size="sm"
      footer={<Button variant="primary" onClick={onClose}>Done</Button>}
    >
      {password ? (
        <div className="flex flex-col gap-2">
          <span className="text-xs font-medium">Temporary password</span>
          <div className="flex items-center gap-2">
            <code ref={code} className="min-w-0 flex-1 rounded-md bg-surface-2 px-3 py-2 text-center font-mono text-base tracking-widest">{password}</code>
            <Button variant="secondary" onClick={() => void copy()} aria-label="Copy the temporary password"><Copy /> Copy</Button>
          </div>
          <p className="text-xs text-fg-muted">You see it only now, so copy it before you close this. They sign in with it, then choose a password of their own.</p>
        </div>
      ) : null}
    </Dialog>
  );
}
