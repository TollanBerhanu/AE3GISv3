import { useEffect, useState } from 'react';
import { Download, Info, UserRound, X } from 'lucide-react';
import type { LessonUpdate } from '@/api/client';
import { useAppStore } from '@/store';
import { useAppShallow } from '@/store/selectors';
import { useIsStudent } from '@/lib/permissions';
import { phaseOf } from '@/features/exercises/model';
import { getNewVersion, showNewText } from '@/features/deployment/actions';
import { Badge, Button, Dialog, IconButton, Tooltip } from '@/ui';
import { closeUpdate, forgetClosed, isClosed } from './closedUpdates';

/** A student's copy whose lesson changed since: one line, until they take it or close it. */
export function SourceBanner() {
  const { id, copied, update, resetting } = useAppShallow((s) => ({
    id: s.backendId, copied: !!s.sourceId, update: s.lessonUpdate, resetting: !!s.activeJob?.params?.reset,
  }));
  const isStudent = useIsStudent();
  const current = copied && !update;
  useEffect(() => { if (id && current) forgetClosed(id); }, [id, current]);
  if (!isStudent || !id || !update || resetting) return null;
  return <UpdateBar key={`${id}:${update.id}`} topologyId={id} update={update} />;
}

function UpdateBar({ topologyId, update }: { topologyId: string; update: LessonUpdate }) {
  const [closed, setClosed] = useState(() => isClosed(topologyId, update.id));
  const [asking, setAsking] = useState(false);
  const { busy, moving } = useAppShallow((s) => ({ busy: s.busy, moving: s.deployStatus === 'deploying' || s.deployStatus === 'destroying' }));
  if (closed) return null;
  const words = update.kind === 'text';
  const show = async () => {
    const st = useAppStore.getState();
    // An open tutorial changes in place, and an exercise someone is at stays open.
    if ((await showNewText()) && update.parts.includes('tutorials') && !st.exercisesOpen) st.setTutorialsOpen(true);
  };
  return (
    <div className="flex items-center gap-2 border-b border-border bg-info-soft px-3 py-1 text-xs text-info [&>svg]:size-3.5 [&>svg]:shrink-0" role="status">
      <Info />
      <span className="min-w-0 flex-1">
        {words
          ? `Your instructor changed ${update.parts.includes('tutorials') ? 'the tutorial' : 'this lesson’s text'}.`
          : 'There is a new version of this lesson. You can finish first: your answers, results, comments and checkpoints stay.'}
      </span>
      {words
        ? <Button size="xs" variant="secondary" disabled={busy} onClick={() => void show()}>Show the new text</Button>
        : <Button size="xs" variant="secondary" disabled={busy || moving} onClick={() => setAsking(true)}><Download /> Get it…</Button>}
      <IconButton label="Close" size="icon-xs" onClick={() => { closeUpdate(topologyId, update.id); setClosed(true); }}><X /></IconButton>
      <NewVersionDialog open={asking} onClose={() => setAsking(false)} />
    </div>
  );
}

/** One question for all of it, whether or not the lab is up. */
function NewVersionDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  const { up, saved, working } = useAppShallow((s) => ({
    up: s.deployStatus === 'deployed',
    saved: !!s.savedState,
    working: s.exercises.find((e) => phaseOf(e) === 'running')?.title,
  }));
  return (
    <Dialog
      open={open}
      onOpenChange={(o) => { if (!o) onClose(); }}
      title="Get the new version?"
      size="md"
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>Not now</Button>
          <Button variant="primary" onClick={() => { onClose(); void getNewVersion(); }}>{up ? 'Stop the lab and get it' : 'Get the new version'}</Button>
        </>
      }
    >
      <div className="flex flex-col gap-2 text-sm text-fg-muted">
        <p>
          This {up ? 'stops your lab and ' : ''}starts the lesson again as your instructor has it now. Your own changes to this copy
          {up ? ' and the files in its lab' : saved ? ' and the lab you saved' : ''} are not kept.
        </p>
        <p>Your answers, results, comments and checkpoints stay.{up ? ' To keep this lab too, save a checkpoint first.' : ''}</p>
        {working ? <p className="text-fg">You haven’t submitted “{working}” yet. Its clock goes on, so you may want to finish it first.</p> : null}
      </div>
    </Dialog>
  );
}

/** Next to the topology's name, for staff with accounts on: whose topology
 *  this is (when it is someone else's: a student's, or another staff
 *  member's for an admin) and whether students see it. Quiet chips with the
 *  detail in a tooltip, rather than a banner. */
export function RecordChips() {
  const { owner, published } = useAppShallow((s) => ({ owner: s.owner, published: s.published }));
  const accounts = useAppStore((s) => !!s.authRequired);
  const me = useAppStore((s) => s.user?.id);
  const isStudent = useIsStudent();
  if (!accounts || isStudent) return null;
  return (
    <>
      {owner && owner.id !== me ? (
        <Tooltip content={`${owner.username}'s topology: saving changes theirs`}>
          <Badge tone="outline" className="max-w-32 shrink-0"><UserRound className="size-3 shrink-0" /><span className="truncate">{owner.username}</span></Badge>
        </Tooltip>
      ) : null}
      {published ? (
        <Tooltip content="Published: its owner's students open their own copy and are offered what is saved">
          <Badge tone="accent" className="shrink-0">Published</Badge>
        </Tooltip>
      ) : null}
    </>
  );
}
