import { useEffect, useRef, useState } from 'react';
import { Check, ChevronRight, ClipboardList, Ellipsis, ListChecks, Pencil, Play, RotateCcw, Trash2, TriangleAlert, Wrench } from 'lucide-react';
import type { ExerciseView } from '@/api/client';
import { cn } from '@/lib/cn';
import { formatDate } from '@/lib/time';
import { useAppShallow } from '@/store/selectors';
import { AgentMark } from '@/features/agent/AgentMark';
import { useAgentStore } from '@/features/agent/agentStore';
import { feedbackSeen, useClassNow } from '@/features/class/now/listen';
import { Markdown } from '@/features/tutorials/Markdown';
import { Badge, Button, Dialog, DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger, IconButton } from '@/ui';
import { FOCUS_HOME } from '@/ui/returnFocus';
import { AiTrySheet } from './AiTrySheet';
import { openAiTry, useAiTry } from './aiTry';
import { checkWork, deleteExercise, editExercise, startExercise, submitExercise } from './actions';
import { TryTimer } from './Clock';
import { FromInstructor, GoalCard } from './GoalCard';
import { ProgressSheet } from './ProgressSheet';
import { atSubmit, countOf, isSealed, newsOf, phaseOf } from './model';
import { useExerciseRole } from './useExercises';

/** What is new from their instructor, for as long as the exercise stays open: reading it
 *  is what makes it old for the server. */
function useNews(view: ExerciseView, works: boolean): Set<string> {
  const now = works ? newsOf(view) : [];
  const [news, setNews] = useState(() => new Set(now));
  if (now.some((k) => !news.has(k))) setNews(new Set([...news, ...now]));
  useEffect(() => { feedbackSeen(view.id); }, [view.id]);
  return news;
}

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
  const agent = useAgentStore((s) => s.status?.mode === 'full');
  const aiOpen = useAiTry((s) => s.openId === view.id);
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
  // One that has to hold can be looked at again before Submit does.
  const checkable = labGoalsLeft || (!sealed && view.goals.some((g) => g.kind === 'check' && g.hold));
  const needsLab = view.needs_lab && !deployed;
  const news = useNews(view, works);
  const page = useRef<HTMLDivElement>(null);
  useEffect(() => { page.current?.querySelector('[data-news]')?.scrollIntoView?.({ block: 'nearest' }); }, []);
  // Start, Submit and Start over take their own button away: the keyboard stays in the exercise.
  const root = useRef<HTMLDivElement>(null);
  const number = view.current_try?.number ?? 0;
  const was = useRef({ phase, number });
  useEffect(() => {
    if (number !== was.current.number) page.current?.scrollTo?.({ top: 0 });
    if ((phase !== was.current.phase || number !== was.current.number) && document.activeElement === document.body) root.current?.focus({ preventScroll: true });
    was.current = { phase, number };
  }, [phase, number]);
  // "Show" on the notice about it, pressed while the exercise is open.
  const asked = useClassNow((s) => (s.showing?.exerciseId === view.id ? s.showing : null));
  useEffect(() => {
    if (!asked) return;
    const all = [...page.current?.querySelectorAll<HTMLElement>('[data-news]') ?? []];
    const el = all.find((x) => x.dataset.news === String(asked.number)) ?? all[0];
    el?.scrollIntoView?.({ block: 'center' });
    el?.focus({ preventScroll: true });
  }, [asked]);

  const start = (
    <Button size="sm" variant="primary" disabled={!works || needsLab || !!busy} loading={busy === 'setup'} title={needsLab ? 'Deploy the lab first' : undefined} onClick={() => void startExercise(view.id)}>
      {busy === 'setup' ? 'Setting up the lab…' : <><Play /> Start</>}
    </Button>
  );

  return (
    <div ref={root} {...FOCUS_HOME} className="flex min-h-0 min-w-0 flex-1 flex-col outline-none">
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
                  {agent ? <DropdownMenuItem onSelect={() => void openAiTry(view.id, view.title)}><AgentMark /> Try with an AI student…</DropdownMenuItem> : null}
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

      {/* Above what scrolls: without it, what the goals ask for may not be there. */}
      {view.problem ? (
        <p role="alert" className="flex shrink-0 items-start gap-1.5 border-b border-border bg-warning-soft px-3 py-2 text-xs text-warning">
          <TriangleAlert className="mt-px size-3.5 shrink-0" aria-hidden /> {view.problem}.
        </p>
      ) : null}
      {view.needs_setup_again && works ? (
        <div className="flex shrink-0 items-center gap-2 border-b border-border bg-info-soft px-3 py-1.5 text-xs text-info">
          <span className="min-w-0 flex-1">This lab was deployed again, so what this exercise puts in it is missing.</span>
          <Button size="xs" variant="secondary" loading={busy === 'setup'} disabled={!!busy} onClick={() => void startExercise(view.id)}><Wrench /> Prepare lab</Button>
        </div>
      ) : null}

      <div ref={page} className="min-h-0 flex-1 space-y-3 overflow-y-auto px-3 py-3">
        {view.instructions.trim() ? <Markdown source={view.instructions} /> : null}
        {phase !== 'submitted' && (view.goals.length > 1 || sealed) ? (
          <p className="text-2xs text-fg-muted">
            {view.goals.length > 1 ? 'Work on these in any order. ' : ''}{sealed ? 'You see your results after you submit.' : ''}
          </p>
        ) : null}
        <ol className="space-y-2">
          {view.goals.map((g, i) => (
            <GoalCard key={g.id} exerciseId={view.id} goal={g} number={i + 1} phase={phase} sealed={sealed} locked={!works} checking={busy === 'check' || busy === 'submit'} accounts={accounts} news={news.has(`${view.current_try?.number ?? 0}/${g.id}`) ? view.current_try?.number : undefined} />
          ))}
        </ol>
        {view.earlier?.length ? (
          <section aria-label="Earlier tries" className="space-y-1 border-t border-border pt-3">
            <h3 className="ae-label text-2xs font-semibold uppercase tracking-wide text-fg-subtle">Earlier tries</h3>
            {view.earlier.map((t) => <EarlierTry key={t.number} t={t} news={news} />)}
          </section>
        ) : null}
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
            <div className="flex flex-wrap items-center gap-x-2 gap-y-1.5">
              {checkable ? (
                <Button size="sm" variant={labGoalsLeft ? 'primary' : 'secondary'} disabled={!!busy || !deployed} loading={busy === 'check'} title={deployed ? undefined : 'Deploy the lab first'} onClick={() => void checkWork(view.id)}>
                  {busy === 'check' ? 'Checking…' : <><ListChecks /> Check my work</>}
                </Button>
              ) : null}
              <Button size="sm" variant={labGoalsLeft ? 'secondary' : 'primary'} disabled={!!busy} onClick={() => setSubmitting(true)}>Submit</Button>
              {view.tutor_allowed && tutor && !tutorOpen ? (
                <Button size="sm" variant="ghost" className="ml-auto" onClick={() => setAgentOpen(true)}><AgentMark /> Ask the tutor</Button>
              ) : null}
              {!deployed && checkable ? <p className="basis-full text-2xs text-fg-muted">Deploy the lab to check your work.</p> : null}
            </div>
          ) : (
            <div className="flex items-center gap-2.5">
              <Button size="sm" variant="secondary" disabled={!!busy || needsLab} loading={busy === 'setup'} title={needsLab ? 'Deploy the lab first' : undefined} onClick={() => setRestarting(true)}>
                {busy === 'setup' ? 'Setting up the lab…' : <><RotateCcw /> Start over</>}
              </Button>
              {needsLab ? <span className="min-w-0 text-2xs text-fg-muted">Deploy the lab first.</span> : null}
            </div>
          )}
        </footer>
      ) : null}

      {submitting ? <SubmitDialog view={view} deployed={deployed} accounts={accounts} first={handsIn && view.current_try?.number === 1} lab={!handsIn ? null : deployed || stopped ? 'copied' : view.needs_lab ? 'missing' : null} onClose={() => setSubmitting(false)} /> : null}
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
          The goals and the clock start from zero, for practice. This try stays below, under “Earlier tries”{accounts ? ', with what your instructor says about it. Your first try is the one they go by' : ''}.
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
      {author && classOpen ? <ProgressSheet exercises={[view]} onClose={() => setClassOpen(false)} /> : null}
      {author && aiOpen ? <AiTrySheet view={view} /> : null}
    </div>
  );
}

/** A try they handed in before: what they answered, and what was said about it. */
function EarlierTry({ t, news }: { t: NonNullable<ExerciseView['earlier']>[number]; news: Set<string> }) {
  const fresh = (id: string) => news.has(`${t.number}/${id}`);
  const anyNew = t.goals.some((g) => fresh(g.id));
  const [open, setOpen] = useState(anyNew);
  const [told, setTold] = useState(anyNew);
  if (anyNew && !told) { setTold(true); setOpen(true); } // said while the exercise is open
  return (
    <div data-news={anyNew ? t.number : undefined} tabIndex={anyNew ? -1 : undefined} className="rounded-md outline-none focus:ring-2 focus:ring-accent/40">
      <button type="button" aria-expanded={open} onClick={() => setOpen(!open)} className="flex w-full items-center gap-1.5 rounded-md px-1 py-1 text-left text-xs text-fg-muted hover:bg-hover hover:text-fg focus-visible:outline-2 focus-visible:outline-ring">
        <ChevronRight className={cn('size-3.5 shrink-0 transition-transform', open && 'rotate-90')} aria-hidden />
        <span className="min-w-0 flex-1 truncate">Try {t.number} · {t.met} of {t.total} goals met · {formatDate(t.submitted_at)}</span>
        {anyNew ? <Badge tone="accent">New</Badge> : null}
      </button>
      {open ? (
        <ol className="space-y-2 py-1.5 pl-6">
          {t.goals.map((g, i) => (
            <li key={g.id} className="space-y-1 text-xs">
              <p className="flex items-start gap-1.5 text-fg">
                {g.met ? <Check className="mt-0.5 size-3.5 shrink-0 text-success" aria-label="Met" /> : <span className="w-3.5 shrink-0 text-center text-fg-subtle" aria-label="Not met">{i + 1}.</span>}
                <span className="min-w-0 wrap-anywhere">{g.title}</span>
              </p>
              {g.answer ? <p className="whitespace-pre-wrap wrap-anywhere pl-5 text-fg-muted">{g.answer}</p> : null}
              {g.comment || fresh(g.id) ? <div className="pl-5"><FromInstructor goal={g} news={fresh(g.id)} /></div> : null}
            </li>
          ))}
        </ol>
      ) : null}
    </div>
  );
}

const counted = (n: number, one: string, many: string) => (n ? `${n} ${n === 1 ? one : many}.` : '');

/** Asks once, looks at the lab a last time, and comes back only if there is something to say. */
function SubmitDialog({ view, deployed, accounts, first, lab, onClose }: {
  view: ExerciseView;
  deployed: boolean;
  accounts: boolean;
  /** Their first try, which is the one their instructor goes by. */
  first: boolean;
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
  const questions = unmet.filter((g) => g.kind !== 'check');
  const unchecked = deployed || sealed ? 0 : unmet.length - questions.length;
  const unanswered = counted(questions.filter((g) => !g.answer).length, 'question isn’t answered', 'questions aren’t answered');
  const wrong = counted(questions.filter((g) => g.answer).length, 'answer isn’t right yet', 'answers aren’t right yet');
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
        sealed ? unanswered : counted(unmet.length, 'goal isn’t met', 'goals aren’t met'),
      ]
    : [
        blind ? `Your lab isn’t deployed, so ${held.length === 1 ? 'a goal' : `${held.length} goals`} can’t be checked${sealed ? '' : ' again'}.${accounts ? ' Your instructor will see that.' : ''}` : '',
        counted(unchecked, 'goal isn’t met', 'goals aren’t met'),
        unanswered,
        wrong,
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
        {first ? <p>Your instructor goes by this try, your first. You can start over afterwards, for practice.</p> : null}
      </div>
    </Dialog>
  );
}
