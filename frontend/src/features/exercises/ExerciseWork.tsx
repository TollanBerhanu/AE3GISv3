import { useState } from 'react';
import { ClipboardList, Ellipsis, ListChecks, Pencil, Play, RotateCcw, Trash2, TriangleAlert, Wrench } from 'lucide-react';
import type { ExerciseView } from '@/api/client';
import { cn } from '@/lib/cn';
import { useAppShallow } from '@/store/selectors';
import { AgentMark } from '@/features/agent/AgentMark';
import { useAgentStore } from '@/features/agent/agentStore';
import { Markdown } from '@/features/tutorials/Markdown';
import { Badge, Button, Dialog, DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger, IconButton } from '@/ui';
import { checkWork, deleteExercise, editExercise, startExercise, submitExercise } from './actions';
import { TryTimer } from './Clock';
import { GoalCard } from './GoalCard';
import { ProgressSheet } from './ProgressSheet';
import { atSubmit, countOf, isSealed, phaseOf } from './model';
import { useExerciseRole } from './useExercises';

/** One exercise, as whoever works on it sees it: instructions, goals in any order,
 *  one button to check them all, and Submit. Its author gets Edit and the class here too. */
export function ExerciseWork({ view, author }: { view: ExerciseView; author: boolean }) {
  const { works, owner } = useExerciseRole();
  const { deployed, accounts, handsIn, stopped } = useAppShallow((s) => ({
    deployed: s.deployStatus === 'deployed',
    accounts: !!s.authRequired,
    handsIn: s.user?.role === 'student',
    stopped: !!s.savedState,
  }));
  const tutor = useAgentStore((s) => s.status?.mode === 'tutor');
  const { tutorOpen, setAgentOpen } = useAppShallow((s) => ({ tutorOpen: s.agentOpen, setAgentOpen: s.setAgentOpen }));
  const [submitting, setSubmitting] = useState(false);
  const [restarting, setRestarting] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [classOpen, setClassOpen] = useState(false);
  const phase = phaseOf(view);
  const sealed = isSealed(view);
  const count = countOf(view, accounts);
  const busy = view.busy?.what ?? null;
  const labGoalsLeft = !sealed && view.goals.some((g) => g.kind === 'check' && !g.met);
  const needsLab = view.needs_lab && !deployed;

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
              {count ? (
                <div className="h-1 overflow-hidden rounded-full bg-surface-2" role="progressbar" aria-valuemin={0} aria-valuemax={count.of} aria-valuenow={count.done} aria-label={sealed ? 'Questions answered' : 'Goals met'}>
                  <div className={cn('h-full rounded-full transition-[width] duration-300', sealed ? 'bg-accent' : 'bg-success')} style={{ width: `${(count.done / count.of) * 100}%` }} />
                </div>
              ) : null}
              <span className="text-2xs tabular-nums text-fg-muted">
                {count?.says ?? 'In progress'}{phase === 'submitted' ? ' · submitted' : ''}{view.current_try && view.current_try.number > 1 ? ` · try ${view.current_try.number}, for practice` : ''}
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
            <span className="min-w-0 flex-1">The lab has to be prepared again for this exercise.</span>
            <Button size="xs" variant="secondary" loading={busy === 'setup'} disabled={!!busy} onClick={() => void startExercise(view.id)}><Wrench /> Prepare lab</Button>
          </div>
        ) : null}
        {phase !== 'submitted' && (view.goals.length > 1 || sealed) ? (
          <p className="text-2xs text-fg-muted">
            {view.goals.length > 1 ? 'Work on these in any order. ' : ''}{sealed ? 'You see your results after you submit.' : ''}
          </p>
        ) : null}
        <ol className="space-y-2">
          {view.goals.map((g, i) => (
            <GoalCard key={g.id} exerciseId={view.id} goal={g} number={i + 1} phase={phase} sealed={sealed} locked={!works} checking={busy === 'check' || busy === 'submit'} accounts={accounts} />
          ))}
        </ol>
      </div>

      {works ? (
        <footer className="shrink-0 border-t border-border px-3 py-2">
          {phase === 'new' ? (
            <div className="flex items-center gap-2.5">
              {start}
              {needsLab || view.time_limit_min ? (
                <span className="min-w-0 text-2xs text-fg-muted" title={needsLab ? undefined : 'Going over is marked. Nothing locks.'}>
                  {needsLab ? 'Deploy the lab first.' : `${view.time_limit_min} min on the clock`}
                </span>
              ) : null}
            </div>
          ) : phase === 'running' ? (
            <div className="flex items-center gap-2">
              {labGoalsLeft ? (
                <Button size="sm" variant="primary" disabled={!!busy || !deployed} loading={busy === 'check'} title={deployed ? undefined : 'Deploy the lab first'} onClick={() => void checkWork(view.id)}>
                  {busy === 'check' ? 'Checking…' : <><ListChecks /> Check my work</>}
                </Button>
              ) : null}
              <Button size="sm" variant={labGoalsLeft ? 'secondary' : 'primary'} disabled={!!busy} onClick={() => setSubmitting(true)}>Submit</Button>
              {view.tutor_allowed && tutor && !tutorOpen ? (
                <Button size="sm" variant="ghost" className="ml-auto" onClick={() => setAgentOpen(true)}><AgentMark /> Ask the tutor</Button>
              ) : null}
              {!deployed && labGoalsLeft ? <span className="text-2xs text-fg-muted">Deploy the lab to check your work.</span> : null}
            </div>
          ) : (
            <Button size="sm" variant="secondary" disabled={!!busy || needsLab} loading={busy === 'setup'} title={needsLab ? 'Deploy the lab first' : undefined} onClick={() => setRestarting(true)}>
              {busy === 'setup' ? 'Setting up the lab…' : <><RotateCcw /> Start over</>}
            </Button>
          )}
        </footer>
      ) : null}

      {submitting ? <SubmitDialog view={view} deployed={deployed} accounts={accounts} lab={!handsIn ? null : deployed || stopped ? 'copied' : view.needs_lab ? 'missing' : null} onClose={() => setSubmitting(false)} /> : null}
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
          The goals and the clock start from zero, for practice.{accounts ? ' Your instructor keeps your first try, and goes by it. Here you will only see the new one.' : ''}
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

/** Asks once, looks at the lab a last time, and comes back only if there is something to say. */
function SubmitDialog({ view, deployed, accounts, lab, onClose }: {
  view: ExerciseView;
  deployed: boolean;
  accounts: boolean;
  /** Whether the instructor gets a copy of the lab (null: nothing to say). */
  lab: 'copied' | 'missing' | null;
  onClose: () => void;
}) {
  const [pressed, setPressed] = useState(false);
  const [sending, setSending] = useState(false);
  const sealed = isSealed(view);
  const { unmet, lost, unseen, held } = atSubmit(view.goals, sealed);
  const checking = sending || !!view.busy;
  // No lab: known before pressing, so it is said before.
  const blind = !deployed && held.length > 0;
  const questions = unmet.filter((g) => g.kind !== 'check').length;
  const unchecked = deployed || sealed ? 0 : unmet.length - questions;
  const unanswered = questions ? `${questions} question${questions === 1 ? ' isn’t' : 's aren’t'} answered.` : '';
  const anyway = pressed || blind;
  const submit = async () => {
    setSending(true);
    const done = await submitExercise(view.id, anyway);
    setSending(false);
    if (done) onClose();
    else if (done === false) setPressed(true);
  };
  const lines = pressed
    ? [
        view.problem ? `${view.problem}.` : '',
        ...lost.map((g) => `“${g.title}” was met, but isn’t true any more.`),
        ...unseen.map((g) => `“${g.title}” couldn’t be checked${sealed ? '' : ' again'}: ${g.problem}.`),
        sealed ? unanswered : unmet.length ? `${unmet.length} goal${unmet.length === 1 ? ' isn’t' : 's aren’t'} met.` : '',
      ]
    : [
        blind ? `Your lab isn’t deployed, so ${held.length === 1 ? 'a goal' : `${held.length} goals`} can’t be checked${sealed ? '' : ' again'}.${accounts ? ' Your instructor will see that.' : ''}` : '',
        unchecked ? `${unchecked} goal${unchecked === 1 ? ' isn’t' : 's aren’t'} met.` : '',
        unanswered,
      ];
  return (
    <Dialog
      open
      onOpenChange={(open) => { if (!open) onClose(); }}
      title={pressed && !checking ? 'Submit anyway?' : 'Submit your work?'}
      size="sm"
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>Keep working</Button>
          <Button variant="primary" loading={checking} onClick={() => void submit()}>{checking ? 'Checking…' : anyway ? 'Submit anyway' : 'Submit'}</Button>
        </>
      }
    >
      <div className="space-y-1.5 text-xs text-fg-muted" aria-live="polite">
        {checking ? null : lines.filter(Boolean).map((line) => <p key={line} className="text-fg">{line}</p>)}
        <p>
          {sealed ? 'This checks your work, stops the clock and shows your results.' : 'This stops the clock and shows the explanations.'}
          {lab === 'copied' ? ' Your instructor gets a copy of your lab.' : lab !== 'missing' ? '' : blind ? ' Your instructor gets no copy of your lab.' : ' Your lab isn’t deployed, so your instructor gets no copy of it.'}
        </p>
      </div>
    </Dialog>
  );
}
