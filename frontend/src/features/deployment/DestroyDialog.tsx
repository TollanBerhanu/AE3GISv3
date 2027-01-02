import { useAppStore } from '@/store';
import { Button, Dialog } from '@/ui';
import { destroyTopology } from './actions';

/** Before destroying a lab: save it to resume later, or destroy it outright. Closing keeps it running. */
export function DestroyDialog() {
  const open = useAppStore((s) => s.destroyDialogOpen);
  const close = () => useAppStore.getState().setDestroyDialogOpen(false);
  const destroy = (save: boolean) => { close(); void destroyTopology({ save }); };

  return (
    <Dialog
      open={open}
      onOpenChange={(o) => { if (!o) close(); }}
      title="Destroy this lab?"
      size="md"
      footer={
        <>
          <Button variant="ghost" className="mr-auto" onClick={close}>Cancel</Button>
          <Button variant="danger-soft" onClick={() => destroy(false)}>Destroy without saving</Button>
          <Button variant="primary" onClick={() => destroy(true)} autoFocus>Save &amp; destroy</Button>
        </>
      }
    >
      <p className="text-sm text-fg-muted">Saved first, the files and services inside its devices are there again when you resume it. Without, they are gone. The design stays either way.</p>
    </Dialog>
  );
}
