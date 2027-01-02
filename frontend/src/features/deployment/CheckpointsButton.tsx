import { useEffect, useState } from 'react';
import { History, Trash2 } from 'lucide-react';
import * as api from '@/api/client';
import { formatDate } from '@/lib/time';
import { useAppStore } from '@/store';
import { useAppShallow } from '@/store/selectors';
import { Button, Dialog, IconButton, Input, Popover, PopoverContent, PopoverTrigger, toast } from '@/ui';
import { goBackTo, saveCheckpoint } from './checkpoints';

/** The lab's named checkpoints: save one while it runs, go back to one, delete one.
 *  Not shown while there is nothing to save and nothing to go back to. */
export function CheckpointsButton({ readOnly }: { readOnly?: boolean }) {
  const { backendId, deployed, saved, dirty, working, open, lastJobId } = useAppShallow((s) => ({
    backendId: s.backendId,
    deployed: s.deployStatus === 'deployed',
    saved: !!s.savedState,
    dirty: s.dirty,
    working: s.busy || !!s.activeJob,
    open: s.checkpointsOpen,
    lastJobId: s.lastJob?.id,
  }));
  const setOpen = useAppStore((s) => s.setCheckpointsOpen);
  const [loaded, setLoaded] = useState<{ id: string; items: api.Checkpoint[] } | null>(null);
  const checkpoints = loaded && loaded.id === backendId ? loaded.items : [];
  const [goingBack, setGoingBack] = useState<api.Checkpoint | null>(null);

  const [deleted, setDeleted] = useState(0);
  // Again when a job finished (it may have added one) and after a delete.
  useEffect(() => {
    if (!backendId) return;
    let current = true;
    void api.listCheckpoints(backendId).then((items) => { if (current) setLoaded({ id: backendId, items }); }, () => {});
    return () => { current = false; };
  }, [backendId, lastJobId, open, deleted]);

  if (!deployed && !checkpoints.length) return null;

  const goBack = (save: boolean) => {
    const target = goingBack;
    setGoingBack(null);
    if (target) void goBackTo(target, { save });
  };
  /** Ask only about what going back would take away. */
  const ask = (c: api.Checkpoint) => {
    setOpen(false);
    if (deployed || saved || dirty || !c.same_lab) setGoingBack(c);
    else void goBackTo(c, { save: false });
  };

  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <IconButton label="Checkpoints" size="icon-sm" variant={open ? 'secondary' : 'ghost'}><History /></IconButton>
      </PopoverTrigger>
      <PopoverContent align="end" className="w-80 p-0" aria-label="Checkpoints">
        {deployed ? <SaveForm count={checkpoints.length} disabled={working || readOnly} /> : null}
        {checkpoints.length ? (
          <ul className="max-h-72 overflow-y-auto p-1">
            {checkpoints.map((c) => (
              <Row
                key={c.id}
                checkpoint={c}
                disabled={working || readOnly}
                onGoBack={() => ask(c)}
                onDeleted={() => setDeleted((n) => n + 1)}
              />
            ))}
          </ul>
        ) : (
          <p className="px-3 py-2.5 text-xs text-fg-muted">Save the running lab here to come back to it later.</p>
        )}
      </PopoverContent>
      <Dialog
        open={!!goingBack}
        onOpenChange={(o) => { if (!o) setGoingBack(null); }}
        title="Save before going back?"
        size="sm"
        footer={
          <>
            <Button variant="danger-soft" onClick={() => goBack(false)}>Don&apos;t save</Button>
            <Button variant="primary" onClick={() => goBack(true)} autoFocus>Save &amp; go back</Button>
          </>
        }
      >
        <p className="text-sm text-fg-muted">
          Going back to “{goingBack?.name}” replaces {deployed ? 'the current devices and their files. The lab restarts, so programs you started by hand stop.'
            : saved ? 'the current devices and the lab you saved when you stopped it.' : 'the current devices.'}
        </p>
      </Dialog>
    </Popover>
  );
}

function SaveForm({ count, disabled }: { count: number; disabled?: boolean }) {
  const saving = useAppStore((s) => s.activeJob?.kind === 'checkpoint');
  const fallback = `Checkpoint ${count + 1}`;
  const [name, setName] = useState('');
  const save = async () => { if (await saveCheckpoint(name.trim() || fallback)) setName(''); };
  return (
    <form className="flex items-center gap-2 border-b border-border p-2" onSubmit={(e) => { e.preventDefault(); void save(); }}>
      <Input value={name} onChange={(e) => setName(e.target.value)} placeholder={fallback} maxLength={80} aria-label="Checkpoint name" className="h-7" />
      <Button type="submit" size="sm" variant="primary" disabled={disabled} loading={saving}>Save</Button>
    </form>
  );
}

function Row({ checkpoint: c, disabled, onGoBack, onDeleted }: { checkpoint: api.Checkpoint; disabled?: boolean; onGoBack: () => void; onDeleted: () => void }) {
  const [confirming, setConfirming] = useState(false);
  const remove = async () => {
    const id = useAppStore.getState().backendId;
    if (!id) return;
    try {
      await api.deleteCheckpoint(id, c.id);
      onDeleted();
    } catch (err) {
      setConfirming(false);
      toast.error('Could not delete the checkpoint', { description: api.errorMessage(err) });
    }
  };
  return (
    <li className="flex items-center gap-1 rounded-md px-2 py-1 hover:bg-hover">
      <div className="min-w-0 flex-1">
        <p className="truncate text-xs font-medium text-fg" title={c.name}>{c.name}</p>
        <p className="text-2xs text-fg-subtle">{formatDate(c.created_at)}</p>
      </div>
      {confirming ? (
        <>
          <Button size="xs" variant="ghost" onClick={() => setConfirming(false)}>Keep</Button>
          <Button size="xs" variant="danger-soft" disabled={disabled} onClick={() => void remove()} autoFocus>Delete</Button>
        </>
      ) : (
        <>
          <Button size="xs" variant="ghost" disabled={disabled} onClick={onGoBack}>Go back</Button>
          <IconButton label={`Delete ${c.name}`} tooltip="Delete" size="icon-xs" disabled={disabled} onClick={() => setConfirming(true)}><Trash2 /></IconButton>
        </>
      )}
    </li>
  );
}
