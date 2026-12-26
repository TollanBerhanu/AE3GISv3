import { useState } from 'react';
import { ClipboardList, Ellipsis, ListChecks, Pencil, Play, RotateCcw, Trash2, TriangleAlert, Wrench } from 'lucide-react';
import type { ExerciseView } from '@/api/client';
import { useAppStore } from '@/store';
import { useAppShallow } from '@/store/selectors';
import { Markdown } from '@/features/tutorials/Markdown';
import { Badge, Button, Dialog, DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger, IconButton, Spinner } from '@/ui';
import { checkWork, deleteExercise, editExercise, startExercise, submitExercise } from './actions';
import { TryTimer } from './Clock';
import { GoalCard } from './GoalCard';
import { ProgressSheet } from './ProgressSheet';
import { metCount, phaseOf } from './model';
import { useExerciseRole } from './useExercises';

/** One exercise, as whoever works on it sees it: instructions, goals in any order,
 *  one button to check them all, and Submit. Its author gets Edit and the class here too. */
export function ExerciseWork({ view, author }: { view: ExerciseView; author: boolean }) {
  const { works, owner } = useExerciseRole();
  const { deployed, accounts } = useAppShallow((s) => ({ deployed: s.deployStatus === 'deployed', accounts: !!s.authRequired }));
  const [submitting, setSubmitting] = useState(false);
  const [lastCheck, setLastCheck] = useState(false);
  const [restarting, setRestarting] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [classOpen, setClassOpen] = useState(false);
  const phase = phaseOf(view);
  const met = metCount(view.goals);
  const total = view.goals.length;
  const busy = view.busy?.what ?? null;
  const labGoalsLeft = view.goals.some((g) => g.kind === 'check' && !g.met);
  const needsLab = view.needs_lab && !deployed;

  // What is left is checked first, so nobody hands in a finished lab unchecked.
  const askToSubmit = async () => {
    setSubmitting(true);
    if (!labGoalsLeft || !deployed) return;
    setLastCheck(true);
    try { await checkWork(view.id); } finally { setLastCheck(false); }
  };

  const start = (
    <Button size="sm" variant="primary" disabled={!works || needsLab || !!busy} loading={busy === 'setup'} title={needsLab ? 'Deploy the lab first' : undefined} onClick={() => void startExercise(view.id)}>
      {busy === 'setup' ? 'Setting up the lab…' : <><Play /> Start</>}
    </Button>
  );

  return (
    <div className="flex min-h-0 min-w-0 flex-1 flex-col">
      <header className="shrink-0 space-y-2 border-b border-border px-3 py-2.5">
        <div className="flex items-center gap-1.5">
          <h2 className="min-w-0 flex-1 truncate text-sm font-semibold text-fg" title={view.title}>{view.title}</h2>
          {owner ? <Badge tone="outline">{owner}’s</Badge> : null}
          {author ? (
            <>
              {accounts ? <Button size="xs" variant="secondary" onClick={() => setClassOpen(true)}><ClipboardList /> Class</Button> : null}
              <Button size="xs" variant="ghost" onClick={() => void editExercise(view.id)}><Pencil /> Edit</Button>
              <DropdownMenu>
                <DropdownMenuTrigger asChild><IconButton label="More" size="icon-xs"><Ellipsis /></IconButton></DropdownMenuTrigger>
                <DropdownMenuContent align="end">
                  <DropdownMenuItem variant="danger" onSelect={() => setDeleting(true)}><Trash2 /> Delete exercise…</DropdownMenuItem>
                </DropdownMenuContent>
              </DropdownMenu>
            </>
          ) : null}
        </div>
        {phase === 'new' ? null : (
          <div className="flex items-center gap-2.5">
            <div className="flex min-w-0 flex-1 flex-col gap-1">
              <div className="h-1 overflow-hidden rounded-full bg-surface-2" role="progressbar" aria-valuemin={0} aria-valuemax={total} aria-valuenow={met} aria-label="Goals met">
                <div className="h-full rounded-full bg-success transition-[width] duration-300" style={{ width: `${(met / total) * 100}%` }} />
              </div>
              <span className="text-2xs tabular-nums text-fg-muted">
                {met} of {total} goals met{phase === 'submitted' ? ' · submitted' : ''}{view.current_try && view.current_try.number > 1 ? ` · practice, try ${view.current_try.number}` : ''}
              </span>
            </div>
            <TryTimer view={view} />
          </div>
        )}
      </header>

      <div className="min-h-0 flex-1 space-y-3 overflow-y-auto px-3 py-3">
        {view.instructions.trim() ? <Markdown source={view.instructions} /> : null}
        {view.problem ? (
          <p role="alert" className="flex items-start gap-1.5 rounded-md bg-warning-soft px-2.5 py-2 text-xs text-warning">
            <TriangleAlert className="mt-px size-3.5 shrink-0" aria-hidden /> {view.problem}.
          </p>
        ) : null}
        {view.needs_setup_again && works ? (
          <div className="flex items-center gap-2 rounded-md bg-info-soft px-2.5 py-1.5 text-xs text-info">
            <span className="min-w-0 flex-1">Your lab was deployed again, so this exercise has to prepare it again.</span>
            <Button size="xs" variant="secondary" loading={busy === 'setup'} disabled={!!busy} onClick={() => void startExercise(view.id)}><Wrench /> Prepare lab</Button>
          </div>
        ) : null}
        <ol className="space-y-2">
          {view.goals.map((g, i) => (
            <GoalCard key={g.id} exerciseId={view.id} goal={g} number={i + 1} phase={phase} locked={!works} checking={busy === 'check'} accounts={accounts} />
          ))}
        </ol>
      </div>

      {works ? (
        <footer className="shrink-0 border-t border-border px-3 py-2">
          {phase === 'new' ? (
            <div className="flex items-center gap-2.5">
              {start}
              <span className="min-w-0 text-2xs text-fg-muted">
                {needsLab ? 'Deploy the lab first.' : view.time_limit_min ? `Starts the clock: ${view.time_limit_min} min. Nothing locks when it runs out.` : 'Starts the clock. There is no time limit.'}
              </span>
            </div>
          ) : phase === 'running' ? (
            <div className="flex items-center gap-2">
              {labGoalsLeft ? (
                <Button size="sm" variant="primary" disabled={!!busy || !deployed} loading={busy === 'check'} title={deployed ? undefined : 'Deploy the lab first'} onClick={() => void checkWork(view.id)}>
                  {busy === 'check' ? 'Checking…' : <><ListChecks /> Check my work</>}
                </Button>
              ) : null}
              <Button size="sm" variant={labGoalsLeft ? 'secondary' : 'primary'} disabled={!!busy} onClick={() => void askToSubmit()}>Submit</Button>
              {!deployed && labGoalsLeft ? <span className="text-2xs text-fg-muted">Deploy the lab to check your work.</span> : null}
            </div>
          ) : (
            <Button size="sm" variant="secondary" disabled={!!busy || needsLab} loading={busy === 'setup'} title={needsLab ? 'Deploy the lab first' : undefined} onClick={() => setRestarting(true)}>
              {busy === 'setup' ? 'Setting up the lab…' : <><RotateCcw /> Start over</>}
            </Button>
          )}
        </footer>
      ) : null}

      <SubmitDialog view={view} open={submitting} onOpenChange={setSubmitting} checking={lastCheck || !!busy} />
      <Dialog
        open={restarting}
        onOpenChange={setRestarting}
        title="Start over?"
        size="sm"
        footer={
          <>
            <Button variant="ghost" onClick={() => setRestarting(false)}>Cancel</Button>
            <Button variant="primary" onClick={() => { setRestarting(false); void startExercise(view.id); }}>Start over</Button>
          </>
        }
      >
        <p className="text-xs text-fg-muted">
          The goals and the clock start from zero, for practice.{accounts ? ' Your first try stays as it is for your instructor.' : ''}
          {view.needs_lab ? ' Your lab keeps what you did in it: destroy and deploy it first if you want it fresh.' : ''}
        </p>
      </Dialog>
      <Dialog
        open={deleting}
        onOpenChange={setDeleting}
        title={`Delete “${view.title}”?`}
        size="sm"
        footer={
          <>
            <Button variant="ghost" onClick={() => setDeleting(false)}>Cancel</Button>
            <Button variant="danger" onClick={() => { setDeleting(false); void deleteExercise(view.id); }}>Delete</Button>
          </>
        }
      >
        <p className="text-xs text-fg-muted">{accounts ? 'Every student’s work on it goes too. ' : ''}This can’t be undone.</p>
      </Dialog>
      {author && classOpen ? <ProgressSheet exerciseId={view.id} title={view.title} onClose={() => setClassOpen(false)} /> : null}
    </div>
  );
}

function SubmitDialog({ view, open, onOpenChange, checking }: { view: ExerciseView; open: boolean; onOpenChange: (open: boolean) => void; checking: boolean }) {
  const left = view.goals.filter((g) => !g.met && !(g.kind === 'written' && g.answer)).length;
  const unread = useAppStore((s) => !!s.authRequired) && view.goals.some((g) => g.kind === 'written' && g.answer && !g.met);
  return (
    <Dialog
      open={open}
      onOpenChange={onOpenChange}
      title="Submit your work?"
      size="sm"
      footer={
        <>
          <Button variant="ghost" onClick={() => onOpenChange(false)}>Keep working</Button>
          <Button variant="primary" disabled={checking} onClick={() => { onOpenChange(false); void submitExercise(view.id); }}>Submit</Button>
        </>
      }
    >
      <div className="space-y-1.5 text-xs text-fg-muted" aria-live="polite">
        {checking ? (
          <p className="flex items-center gap-1.5"><Spinner className="size-3" /> Checking your work…</p>
        ) : (
          <p className="text-fg">{left ? `${left} goal${left === 1 ? ' isn’t' : 's aren’t'} met yet.` : 'Every goal is met or answered.'}</p>
        )}
        <p>This stops the clock and shows the explanation of every goal.{unread ? ' Your instructor reads your written answers.' : ''}</p>
      </div>
    </Dialog>
  );
}
